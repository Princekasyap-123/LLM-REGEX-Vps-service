import asyncio
import json
import time

import httpx
import pytest
from fastapi.testclient import TestClient

from conftest import sample
from structurer import pipeline, store
from structurer.dbapi import ApiError, api
from structurer.main import app


@pytest.fixture(autouse=True)
def fresh_db(tmp_path):
    store.init(str(tmp_path / "t.db"))
    yield


class FakeDb:
    """DB API ka nakli version: known phones + saved records."""
    def __init__(self, known=()):
        self.known = set(known)
        self.saved = []
        self.fail_save = 0
        self.check_calls = 0

    async def exists(self, client, phone, email, tag):
        self.check_calls += 1
        return phone in self.known or (email or "").lower() in self.known

    async def save(self, client, payload, tag):
        if self.fail_save:
            self.fail_save -= 1
            raise ApiError("DB API rejected: 500 boom")
        self.saved.append(payload)
        self.known.add(payload["mobile"])
        return {"status": True, "data": {"id": 1000 + len(self.saved)}}


@pytest.fixture
def fake(monkeypatch):
    f = FakeDb()
    monkeypatch.setattr(api, "exists", f.exists)
    monkeypatch.setattr(api, "save", f.save)
    return f


def run(coro):
    return asyncio.run(coro)


def test_already_parsed_phone_is_not_queued(fake, monkeypatch):
    from structurer import config
    monkeypatch.setattr(config, "SUBMIT_API_CHECK", True)
    fake.known.add("9999368246")
    async def go():
        async with httpx.AsyncClient() as c:
            return await pipeline.submit_candidate(c, sample("ritesh.txt"), "recruiter.shine.com", 1)
    code, body = run(go())
    assert code == 200
    assert body["status"] == "already_parsed" and body["message"] == "Candidate already parsed"
    assert store.rows("SELECT COUNT(*) c FROM jobs WHERE status='queued'")[0]["c"] == 0


def test_new_candidate_parsed_and_saved(fake):
    async def go():
        async with httpx.AsyncClient() as c:
            code, body = await pipeline.submit_candidate(c, sample("ritesh.txt"), "recruiter.shine.com", 1)
            assert code == 202 and body["status"] == "queued"
            job = store.claim_job()
            await pipeline.process(job, c)
            return body["id"]
    jid = run(go())
    job = store.rows("SELECT * FROM jobs WHERE id=?", (jid,))[0]
    assert job["status"] == "done" and job["via"] == "parser" and job["key_used"] is None
    saved = fake.saved[0]
    assert saved["mobile"] == "9999368246" and saved["domain"] == "recruiter.shine.com"
    assert saved["created_by"] == 1 and "createdBy" not in saved
    d = saved["data"]
    assert d["name"] == "Ritesh Rathi" and d["current_location"] == "Delhi"
    assert d["current_salary"] == 420000 and d["total_experience"] == 6
    assert d["preferred_location"] == ["Gurugram", "Delhi"]
    assert d["functional_area"] == "Business Development Manager"
    assert d["educations"][0]["endYear"] == 2014 and d["highestQualification_year"] == 2014
    assert store.seen_has("9999368246")            # ab local cache se bhi pata chalega


def test_second_submit_after_done_skips_without_api_call(fake):
    async def go():
        async with httpx.AsyncClient() as c:
            await pipeline.submit_candidate(c, sample("ritesh.txt"), "recruiter.shine.com", 1)
            await pipeline.process(store.claim_job(), c)
            before = fake.check_calls
            code, body = await pipeline.submit_candidate(c, sample("ritesh.txt"), "recruiter.shine.com", 1)
            return code, body, fake.check_calls - before
    code, body, extra_calls = run(go())
    assert body["status"] == "already_parsed" and extra_calls == 0     # local cache se


def test_worker_rechecks_and_skips_if_added_meanwhile(fake):
    async def go():
        async with httpx.AsyncClient() as c:
            await pipeline.submit_candidate(c, sample("ritesh.txt"), "recruiter.shine.com", 1)
            fake.known.add("9999368246")           # queue mein aane ke baad kisi aur ne insert kar diya
            await pipeline.process(store.claim_job(), c)
    run(go())
    assert store.rows("SELECT status FROM jobs")[0]["status"] == "already_parsed"
    assert fake.saved == []


def test_no_save_url_holds_then_saves_after_restart(fake, monkeypatch):
    from structurer import config
    monkeypatch.setattr(config, "SENIORS_URL", "")
    async def go():
        async with httpx.AsyncClient() as c:
            await pipeline.submit_candidate(c, sample("ritesh.txt"), "recruiter.shine.com", 1)
            await pipeline.process(store.claim_job(), c)
            assert store.rows("SELECT status FROM jobs")[0]["status"] == "parsed"
            assert fake.saved == []
            monkeypatch.setattr(config, "SENIORS_URL", "http://dbapi.test/save")
            store.recover()                                  # restart
            await pipeline.process(store.claim_job(), c)
    run(go())
    assert store.rows("SELECT status FROM jobs")[0]["status"] == "done" and len(fake.saved) == 1


def test_save_failure_retries_without_second_parse(fake, monkeypatch):
    fake.fail_save = 1
    calls = {"llm": 0}
    async def fake_llm(client, text, schema, tag):
        calls["llm"] += 1
        return {"name": "Ritesh Rathi", "skills": ["sales"]}, 1
    monkeypatch.setattr(pipeline, "llm_structure", fake_llm)

    async def go():
        async with httpx.AsyncClient() as c:
            await pipeline.submit_candidate(c, sample("ritesh.txt"), "other-portal.com", 1)
            job = store.claim_job()
            try:
                await pipeline.process(job, c)
            except ApiError as e:
                store.retry_or_fail(job, str(e), "DB API")
            store.run("UPDATE jobs SET next_try=0")
            await pipeline.process(store.claim_job(), c)
    run(go())
    job = store.rows("SELECT * FROM jobs")[0]
    assert job["status"] == "done" and job["via"] == "llm" and job["attempts"] == 1
    assert calls["llm"] == 1                         # LLM sirf ek baar chala


def test_check_fails_closed_then_open(fake, monkeypatch):
    async def boom(client, phone, email, tag):
        raise ApiError("check API 500")
    monkeypatch.setattr(api, "exists", boom)
    async def go():
        async with httpx.AsyncClient() as c:
            code, body = await pipeline.submit_candidate(c, sample("ritesh.txt"), "recruiter.shine.com", 1)
            assert code == 202                       # submit par API down: queue ho gaya
            with pytest.raises(ApiError):
                await pipeline.process(store.claim_job(), c)    # fail-closed: duplicate nahi banega
    run(go())


def test_short_text_skipped(fake):
    async def go():
        async with httpx.AsyncClient() as c:
            await pipeline.submit_candidate(c, "9999368246\nRitesh", "recruiter.shine.com", 1)
            await pipeline.process(store.claim_job(), c)
    run(go())
    assert store.rows("SELECT status FROM jobs")[0]["status"] == "skipped"


def test_fast_intake_skips_api_check_but_worker_still_dedups(fake):
    fake.known.add("9999368246")
    async def go():
        async with httpx.AsyncClient() as c:
            code, body = await pipeline.submit_candidate(c, sample("ritesh.txt"), "recruiter.shine.com", 1)
            assert code == 202 and fake.check_calls == 0      # submit par API call nahi
            await pipeline.process(store.claim_job(), c)
    run(go())
    assert store.rows("SELECT status FROM jobs")[0]["status"] == "already_parsed" and fake.saved == []


def test_batch_submit_and_latency_stats(fake):
    hdr = {"x-api-key": "test-key"}
    with TestClient(app) as client:
        items = [{"text": sample("ritesh.txt"), "portal": "recruiter.shine.com"},
                 {"text": sample("divay.txt"), "portal": "recruiter.shine.com"}]
        r = client.post("/submit/batch", json={"items": items}, headers=hdr)
        assert r.status_code == 200 and r.json()["count"] == 2
        assert [x["http"] for x in r.json()["results"]] == [202, 202]
        for _ in range(40):
            if len(fake.saved) == 2:
                break
            time.sleep(0.25)
        assert len(fake.saved) == 2
        assert "db_api_latency" in client.get("/stats", headers=hdr).json()
        store.run("DELETE FROM jobs")                  # lifespan DB shared hai: doosre tests ko saaf do
        store.run("DELETE FROM seen_phones")


def test_http_end_to_end(fake, monkeypatch):
    from structurer import config
    monkeypatch.setattr(config, "SUBMIT_API_CHECK", True)
    hdr = {"x-api-key": "test-key"}
    with TestClient(app) as client:
        assert client.post("/submit", json={"text": "x"}).status_code == 401
        r = client.post("/check", json={"phone": "+91 99993 68246"}, headers=hdr)
        assert r.json()["status"] == "new"
        r = client.post("/submit", json={"text": sample("divay.txt"), "portal": "recruiter.shine.com",
                                         "createdBy": 1}, headers=hdr)
        assert r.status_code == 202
        jid = r.json()["id"]
        for _ in range(40):                          # background worker ka intezar
            j = client.get(f"/jobs/{jid}", headers=hdr).json()
            if j["status"] in ("done", "failed", "skipped"):
                break
            time.sleep(0.25)
        assert j["status"] == "done", j
        st = client.get("/stats", headers=hdr).json()
        assert st["done_by_method"].get("parser") == 1
        assert "queued" in client.get("/logs?lines=500", headers=hdr).text
        assert client.get("/dashboard").status_code == 200
        fake.known.add("9999368246")
        r = client.post("/check", json={"phone": "9999368246"}, headers=hdr)
        assert r.json() == {"phone": "9999368246", "email": None, "exists": True, "status": "already_parsed",
                            "message": "Candidate already parsed"}
        r = client.post("/submit", json={"text": sample("ritesh.txt")}, headers=hdr)
        assert r.status_code == 200 and r.json()["status"] == "already_parsed"


def test_save_says_already_exists_marks_already_parsed_without_check(fake, monkeypatch):
    from structurer.dbapi import AlreadyExists
    async def exists_raises(client, payload, tag):
        raise AlreadyExists("User Already Exists")
    monkeypatch.setattr(api, "save", exists_raises)
    async def go():
        async with httpx.AsyncClient() as c:
            await pipeline.submit_candidate(c, sample("ritesh.txt"), "recruiter.shine.com", 1)
            before = fake.check_calls
            await pipeline.process(store.claim_job(), c)
            return fake.check_calls - before
    extra = run(go())
    assert store.rows("SELECT status FROM jobs")[0]["status"] == "already_parsed"
    assert store.seen_has("9999368246")
    assert extra == 1                                  # sirf worker ka pehla precheck, save ke baad confirm nahi


def test_no_phone_is_skipped_not_sent(fake):
    async def go():
        async with httpx.AsyncClient() as c:
            await pipeline.submit_candidate(c, sample("mohammed.txt"), "recruiter.shine.com", 1)
            await pipeline.process(store.claim_job(), c)
    run(go())
    assert store.rows("SELECT status FROM jobs")[0]["status"] == "skipped" and fake.saved == []


def test_llm_check_mode_parser_job_skips_api_check(fake, monkeypatch):
    from structurer import config
    monkeypatch.setattr(config, "WORKER_API_CHECK", "llm")
    async def go():
        async with httpx.AsyncClient() as c:
            await pipeline.submit_candidate(c, sample("ritesh.txt"), "recruiter.shine.com", 1)
            before = fake.check_calls
            await pipeline.process(store.claim_job(), c)
            return fake.check_calls - before
    assert run(go()) == 0                              # parser path: check API call nahi
    assert store.rows("SELECT status, via FROM jobs")[0] == {"status": "done", "via": "parser"}


def test_llm_check_mode_still_checks_before_llm(fake, monkeypatch):
    from structurer import config
    monkeypatch.setattr(config, "WORKER_API_CHECK", "llm")
    fake.known.add("9999368246")
    async def no_llm(*a, **k):
        raise AssertionError("LLM must not run for a known duplicate")
    monkeypatch.setattr(pipeline, "llm_structure", no_llm)
    async def go():
        async with httpx.AsyncClient() as c:
            await pipeline.submit_candidate(c, sample("ritesh.txt"), "other-portal.com", 1)
            await pipeline.process(store.claim_job(), c)
    run(go())
    assert store.rows("SELECT status FROM jobs")[0]["status"] == "already_parsed" and fake.saved == []


# ------------------------------------------------------------------ bulk save
class FakeBulk:
    """White Force bulk API ka nakli version: {inserted_mobiles, duplicate_mobiles} wapas karta hai."""
    def __init__(self, known=()):
        self.known, self.calls, self.fail = set(known), [], 0
        self.drop = set()                            # in mobiles ka koi natija nahi (failed jaisa)

    async def save_bulk(self, client, payloads, tag):
        if self.fail:
            self.fail -= 1
            raise ApiError("bulk save rejected: 500 boom")
        self.calls.append(payloads)
        ins, dup = [], []
        for p in payloads:
            m = p["mobile"]
            if m in self.drop:
                continue
            (dup if m in self.known else ins).append(m)
            self.known.add(m)
        return {"status": True, "data": {"total_received": len(payloads), "inserted": len(ins),
                "inserted_mobiles": ins, "duplicates": len(dup), "duplicate_mobiles": dup,
                "failed": 0, "errors": []}}


@pytest.fixture
def bulk(fake, monkeypatch):
    from structurer import config
    b = FakeBulk()
    monkeypatch.setattr(config, "BULK_SAVE_URL", "http://dbapi.test/bulk")
    monkeypatch.setattr(api, "save_bulk", b.save_bulk)
    async def single_must_not_run(*a, **k):
        raise AssertionError("single save API must not be used in bulk mode")
    monkeypatch.setattr(api, "save", single_must_not_run)
    return b


def _submit_and_process(names):
    async def go():
        async with httpx.AsyncClient() as c:
            for n in names:
                await pipeline.submit_candidate(c, sample(n), "recruiter.shine.com", 1)
            for _ in names:
                await pipeline.process(store.claim_job(), c)
    run(go())


def _flush(**kw):
    async def go():
        async with httpx.AsyncClient() as c:
            return await pipeline.flush_ready(c, **kw)
    return run(go())


def test_bulk_jobs_wait_ready_then_one_call_saves_all(bulk):
    _submit_and_process(["ritesh.txt", "divay.txt"])
    st = {r["status"] for r in store.rows("SELECT status FROM jobs")}
    assert st == {"ready"} and bulk.calls == []              # structure ho gaye, abhi save nahi
    assert _flush(force=True) == 2
    assert len(bulk.calls) == 1 and len(bulk.calls[0]) == 2   # ek hi API call, 2 candidates
    assert bulk.calls[0][0]["data"]["name"] and bulk.calls[0][0]["created_by"] == 1
    assert {r["status"] for r in store.rows("SELECT status FROM jobs")} == {"done"}
    assert store.seen_has("9999368246")


def test_bulk_duplicates_become_already_parsed(bulk):
    bulk.known.add("9999368246")
    _submit_and_process(["ritesh.txt", "divay.txt"])
    _flush(force=True)
    by = {r["status"] for r in store.rows("SELECT status FROM jobs")}
    assert by == {"already_parsed", "done"}
    assert store.seen_has("9999368246")


def test_bulk_not_inserted_mobile_is_retried_and_reused_without_reparse(bulk):
    bulk.drop.add("9999368246")
    _submit_and_process(["ritesh.txt", "divay.txt"])
    _flush(force=True)
    r = store.rows("SELECT status, attempts, result FROM jobs ORDER BY id")
    assert [x["status"] for x in r] == ["queued", "done"] and r[0]["attempts"] == 1 and r[0]["result"]
    bulk.drop.clear()
    store.run("UPDATE jobs SET next_try=0")
    async def go():
        async with httpx.AsyncClient() as c:
            await pipeline.process(store.claim_job(), c)       # result reuse -> ready
            await pipeline.flush_ready(c, force=True)
    run(go())
    assert {x["status"] for x in store.rows("SELECT status FROM jobs")} == {"done"}


def test_bulk_whole_batch_api_failure_retries_every_job(bulk):
    bulk.fail = 1
    _submit_and_process(["ritesh.txt", "divay.txt"])
    _flush(force=True)
    assert [x["status"] for x in store.rows("SELECT status FROM jobs")] == ["queued", "queued"]
    store.run("UPDATE jobs SET next_try=0")
    async def go():
        async with httpx.AsyncClient() as c:
            for _ in range(2):
                await pipeline.process(store.claim_job(), c)
            await pipeline.flush_ready(c, force=True)
    run(go())
    assert {x["status"] for x in store.rows("SELECT status FROM jobs")} == {"done"}


def test_bulk_batch_size_cap_and_partial_batch_waits(bulk, monkeypatch):
    from structurer import config
    monkeypatch.setattr(config, "BULK_SIZE", 2)
    monkeypatch.setattr(config, "BULK_MAX_WAIT", 3600)
    for i in range(3):
        jid = store.add_job(f"h{i}", "shine", 1, "x")
        store.set_job(jid, status="ready", result=json.dumps({"mobile": f"900000000{i}", "name": "N"}))
    assert _flush() == 2                                       # poora batch (2) turant, 3rd baaki
    assert _flush() == 1                                       # 1 ready, aur koi job aane wali nahi -> turant
    store.add_job("hq", "shine", 1, "x")                       # ek queued job aane wali hai
    jid = store.add_job("hr", "shine", 1, "x")
    store.set_job(jid, status="ready", result=json.dumps({"mobile": "9111111111", "name": "N"}))
    assert _flush() == 0                                       # partial + aur jobs aa rahi + max_wait baaki


def test_bulk_same_mobile_only_once_per_batch(bulk):
    for i in range(2):
        jid = store.add_job(f"s{i}", "shine", 1, "x")
        store.set_job(jid, status="ready", result=json.dumps({"mobile": "9222222222", "name": "N",
                                                              "email": None, "phone": "9222222222"}))
    assert _flush(force=True) == 1 and len(bulk.calls[0]) == 1
    assert _flush(force=True) == 1                             # doosri agle batch mein -> duplicate
    assert sorted(r["status"] for r in store.rows("SELECT status FROM jobs")) == ["already_parsed", "done"]


def test_restart_requeues_saving_jobs_as_ready(bulk):
    jid = store.add_job("sv", "shine", 1, "x")
    store.set_job(jid, status="saving", result="{}")
    store.recover()
    assert store.rows("SELECT status FROM jobs")[0]["status"] == "ready"


def test_bulk_end_to_end_http(bulk):
    hdr = {"x-api-key": "test-key"}
    with TestClient(app) as client:
        store.run("DELETE FROM jobs")                          # lifespan DB shared hai: pichhle tests ka kachra hatao
        store.run("DELETE FROM seen_phones")
        items = [{"text": sample(n), "portal": "recruiter.shine.com"} for n in ("ritesh.txt", "divay.txt")]
        assert client.post("/submit/batch", json={"items": items}, headers=hdr).status_code == 200
        for _ in range(60):                                    # worker + bulk_saver (background)
            if len(bulk.known) == 2:
                break
            time.sleep(0.25)
        assert len(bulk.known) == 2 and len(bulk.calls) == 1   # dono ek hi bulk call mein
        for _ in range(20):
            sts = {r["status"] for r in store.rows("SELECT status FROM jobs")}
            if sts == {"done"}:
                break
            time.sleep(0.25)
        assert sts == {"done"}
        store.run("DELETE FROM jobs")
        store.run("DELETE FROM seen_phones")
