"""The web layer, with fake Yahoo data and a fake LLM. No network."""

import json
import time

import pytest
from fastapi.testclient import TestClient
from test_ticker_mode import NEWS, PEERS, FakeLLM, FakeSource, company, ideas, memo_answer, rate, risk_answer

from api.main import create_app
from deallens.llm.base import LLMError
from deallens.pipeline import Run, asking_price, execute
from deallens.schemas import RunRequest


class App:
    """The app with scripted LLM answers, one list per run or retry."""

    def __init__(self, tmp_path):
        self.runs_dir, self.scripts, self.llms = tmp_path, [], []
        peers = [company(t, cap=(10 + i) * 1e9) for i, t in enumerate(PEERS)]
        self.source = FakeSource(company("TARGET.NS", "Target Limited"), *peers)
        self.app = create_app(tmp_path, self.provider, self.work, tmp_path / "no-frontend")

    def provider(self):
        self.llms.append(FakeLLM(*(self.scripts.pop(0) if self.scripts else [])))
        return self.llms[-1]

    async def work(self, run, llm):
        await execute(run, llm, self.source, rate, lambda ticker, name: NEWS)


GOOD = [ideas(*PEERS), risk_answer(), memo_answer()]


@pytest.fixture
def app(tmp_path):
    return App(tmp_path)


@pytest.fixture
def client(app):
    with TestClient(app.app, base_url="http://localhost") as c:
        yield c


def wait(client, run_id):
    for _ in range(200):
        run = client.get(f"/api/runs/{run_id}").json()
        if run["state"] != "running":
            return run
        time.sleep(0.02)
    raise AssertionError("the run never finished")


def start(client, app, script=GOOD, **body):
    app.scripts.append(script)
    reply = client.post("/api/runs", json={"ticker": " target.ns ", **body})
    assert reply.status_code == 201, reply.text
    return reply.json()["run_id"]


def test_run_from_start_to_memo(client, app):
    run_id = start(client, app, asking_price=700)
    run = wait(client, run_id)
    assert run["state"] == "complete" and run["verdict"]["verdict"] == "Buy with Protections"
    assert run["deal"]["asking_price_equity"] == 700 and "INR 700 crore" in run["memo"]
    assert run["base"]["blended"] == run["valuation"]["blended"]
    row = client.get("/api/runs").json()[0]
    assert (row["run_id"], row["state"], row["company_name"]) == (run_id, "complete", "Target Limited")


def test_events_replay_after_a_refresh_and_can_resume(client, app):
    run_id = start(client, app)
    first = client.get(f"/api/runs/{run_id}/events").text  # stays open until the run ends
    data = [json.loads(x[6:]) for x in first.splitlines() if x.startswith("data: ")]
    assert [e["event"] for e in data[:-1]] == ["stage_started", "stage_done"] * 7 + ["complete"]
    assert "event: end" in first and "tokens" in data[1]
    # A refreshed page gets everything again; a dropped connection only what it missed.
    assert client.get(f"/api/runs/{run_id}/events").text == first
    rest = client.get(f"/api/runs/{run_id}/events", headers={"Last-Event-ID": "14"}).text
    assert rest.count("id: ") == 1 and "complete" in rest


def test_retry_keeps_finished_stages(client, app):
    run_id = start(client, app, [ideas(*PEERS), "bad", "still bad"])
    run = wait(client, run_id)
    assert run["state"] == "failed" and "risk" in [k for k, s in run["status"]["stages"].items() if s["error"]]

    app.scripts.append([risk_answer(), memo_answer()])  # no peers answer: it isn't asked again
    assert client.post(f"/api/runs/{run_id}/retry").status_code == 202
    run = wait(client, run_id)
    assert run["state"] == "complete" and len(app.llms[-1].calls) == 2
    assert client.post(f"/api/runs/{run_id}/retry").status_code == 409


def test_preview_changes_the_value_but_saves_nothing(client, app):
    run_id = start(client, app, asking_price=700)
    before = wait(client, run_id)
    calls = sum(len(llm.calls) for llm in app.llms)
    dcf = before["valuation"]["dcf"]

    def preview(**overrides):
        reply = client.post(f"/api/runs/{run_id}/preview", json=overrides)
        assert reply.status_code == 200, reply.text
        return reply.json()["valuation"]

    # Sending the calculated values back must change nothing.
    same = preview(
        growth=dcf["years"][0]["growth"],
        discount_rate=dcf["wacc"]["wacc"],
        terminal_growth=dcf["terminal_growth"],
        ebit_margin=before["base"]["ebit_margin"],
    )
    assert same["blended"]["mid"] == pytest.approx(before["valuation"]["blended"]["mid"])
    assert preview(growth=0.2)["dcf"]["equity"]["mid"] > dcf["equity"]["mid"]
    assert preview(discount_rate=0.2)["dcf"]["equity"]["mid"] < dcf["equity"]["mid"]
    assert preview(ebit_margin=0.05)["dcf"]["equity"]["mid"] < dcf["equity"]["mid"]
    assert preview(excluded_peers=["P6.NS"])["peer_count"] == 6
    few = client.post(f"/api/runs/{run_id}/preview", json={"excluded_peers": PEERS[:4]}).json()
    assert few["verdict"]["verdict"] == "Manual Review" and few["valuation"]["confidence"] == "Low"
    assert client.post(f"/api/runs/{run_id}/preview", json={"excluded_peers": PEERS}).status_code == 200

    assert wait(client, run_id) == before
    assert sum(len(llm.calls) for llm in app.llms) == calls


def test_recalculate_marks_the_memo_stale_and_a_rewrite_clears_it(client, app):
    run_id = start(client, app, asking_price=700)
    before = wait(client, run_id)
    changes = {"growth": 0.2, "excluded_peers": ["P6.NS"]}
    assert client.post(f"/api/runs/{run_id}/recalculate", json=changes).status_code == 200
    run = wait(client, run_id)
    assert run["status"]["memo_stale"] and run["memo"] == before["memo"]
    assert run["valuation"]["overrides"]["growth"] == 0.2
    assert run["base"] == before["base"]  # reset still goes back to the calculated values
    assert run["market_check"]["fair_mid"] == run["valuation"]["blended"]["mid"]

    app.scripts.append([memo_answer()])
    assert client.post(f"/api/runs/{run_id}/memo").status_code == 202
    run = wait(client, run_id)
    assert run["state"] == "complete" and not run["status"]["memo_stale"]
    assert "based on 6 peers" in run["memo"] and "Changed by you: revenue growth, peers" in run["memo"]


def test_price_is_converted_to_the_currency_of_the_valuation():
    # INR 5,000 crore is INR 50bn, or USD 500 million at 0.01.
    request = RunRequest(ticker="INFY.NS", asking_price=5000, price_currency="INR")
    assert asking_price(request, "USD", rate) == pytest.approx(500)
    assert asking_price(request, "INR", rate) == 5000
    assert asking_price(RunRequest(ticker="X", asking_price=7), "USD", rate) == 7
    assert asking_price(RunRequest(ticker="X"), "USD", rate) is None


def test_a_run_cut_off_by_closing_the_app_can_be_continued(tmp_path):
    run = Run.create(RunRequest(ticker="TARGET.NS"), tmp_path)
    run.status.stages["peers"].state = "running"
    run.save_status()
    app = App(tmp_path)
    with TestClient(app.app, base_url="http://localhost") as client:
        saved = client.get(f"/api/runs/{run.id}").json()
        assert saved["state"] == "failed" and "closed" in saved["status"]["stages"]["peers"]["error"]
        app.scripts.append(GOOD)
        client.post(f"/api/runs/{run.id}/retry")
        assert wait(client, run.id)["state"] == "complete"


def test_missing_key_is_explained(tmp_path):
    def no_key():
        raise LLMError("GROQ_API_KEY is empty.")

    with TestClient(create_app(tmp_path, no_key, frontend=tmp_path / "x"), base_url="http://localhost") as client:
        assert client.get("/api/config").json() == {"ready": False, "problem": "GROQ_API_KEY is empty."}
        reply = client.post("/api/runs", json={"ticker": "TCS.NS"})
        assert reply.status_code == 400 and "GROQ_API_KEY" in reply.json()["detail"]
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize(
    "body",
    [{"ticker": ""}, {"ticker": "../x"}, {"ticker": "A B"}, {"ticker": "A", "asking_price": -1}, {"ticker": "A", "price_currency": "euros"}],
)
def test_bad_input_is_refused(client, body):
    assert client.post("/api/runs", json=body).status_code == 422


def test_only_this_computer_and_this_site(client, app):
    assert client.get("/api/runs", headers={"Host": "evil.example"}).status_code == 400
    evil = client.post("/api/runs", json={"ticker": "TARGET.NS"}, headers={"Origin": "https://evil.example"})
    assert evil.status_code == 403 and app.llms == []
    for run_id in ("missing", "..", "%2e%2e%5c", "..%5c..%5cconfig"):
        assert client.get(f"/api/runs/{run_id}").status_code == 404


def test_one_broken_run_does_not_hide_the_others(client, app, tmp_path):
    run_id = start(client, app)
    wait(client, run_id)
    (tmp_path / "broken").mkdir()
    (tmp_path / "broken" / "status.json").write_text("{", encoding="utf-8")
    assert [r["run_id"] for r in client.get("/api/runs").json()] == [run_id]
