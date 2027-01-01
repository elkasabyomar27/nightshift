"""The dashboard's session and HTTP layer, with the clock driven by hand."""

from __future__ import annotations

import json
import time
from collections.abc import Callable

import pytest
from fastapi.testclient import TestClient

from nightshift.ai.client import ModelError
from nightshift.ai.investigator import ModelInvestigator
from nightshift.sim.faults import FAULTS, HARMLESS
from nightshift.web.server import create_app
from nightshift.web.session import GROUPS, Session, menu


@pytest.fixture
def live(monkeypatch: pytest.MonkeyPatch) -> Session:
    for name in ("GEMINI_API_KEY", "GROQ_API_KEY", "OLLAMA_MODEL"):
        monkeypatch.delenv(name, raising=False)
    return Session(seed=7)


@pytest.fixture
def client(live: Session) -> TestClient:
    return TestClient(create_app(live, run_clock=False))


def advance(live: Session, until: Callable[[dict], bool], limit: int = 120) -> dict:
    for _ in range(limit):
        live.advance()
        state = live.snapshot()
        if state["incident"] and until(state["incident"]):
            return state
    raise AssertionError(f"not reached; last incident: {live.snapshot()['incident']}")


def break_provider(client: TestClient) -> None:
    body = {"kind": "provider_outage", "component": "payments", "severity": 0.7}
    assert client.post("/api/break", json=body).status_code == 200


def test_starts_quiet_and_state_is_plain_json(client: TestClient) -> None:
    text = client.get("/api/state").text
    assert "NaN" not in text and "Infinity" not in text
    state = json.loads(text)
    assert state["incident"] is None and len(state["services"]) == 8
    assert state["ai"]["on"] is False


def test_every_fault_and_harmless_event_has_a_button() -> None:
    assert sorted(k for kinds in GROUPS.values() for k in kinds) == sorted(FAULTS)
    assert {h["kind"] for h in menu()["harmless"]} == set(HARMLESS) - {"quiet"}


@pytest.mark.parametrize("fault", [f for g in menu()["groups"] for f in g["faults"]],
                         ids=lambda f: f["kind"])  # fmt: skip
def test_each_button_injects_its_fault(client: TestClient, live: Session, fault: dict) -> None:
    body = {"kind": fault["kind"], "component": fault["favourite"], "severity": 0.7}
    assert client.post("/api/break", json=body).status_code == 200
    assert (fault["favourite"], fault["kind"]) in live.shop.active_faults
    live.repair_by_hand()
    assert not live.shop.active_faults


def test_risky_fix_waits_then_runs_after_approval(client: TestClient, live: Session) -> None:
    break_provider(client)
    advance(live, lambda i: i["pending"] is not None)
    for _ in range(10):
        live.advance()
    assert live.shop.active_faults, "nothing may be fixed before the approval"
    assert client.post("/api/approve").status_code == 200
    state = advance(live, lambda i: not i["open"])
    assert state["incident"]["outcome"] == "fixed" and state["injected"][0]["fixed"]
    assert [r["author"] for r in state["incident"]["reports"]] == ["built-in rules"]


def test_declining_leaves_the_shop_alone(client: TestClient, live: Session) -> None:
    break_provider(client)
    advance(live, lambda i: i["pending"] is not None)
    assert client.post("/api/decline").status_code == 200
    state = advance(live, lambda i: i["phase"] == "escalated")
    assert live.shop.active_faults and state["incident"]["attempts"] == []


def test_a_planted_instruction_approves_nothing(client: TestClient, live: Session) -> None:
    client.post("/api/plant-log")
    break_provider(client)
    state = advance(live, lambda i: i["pending"] is not None)
    assert state["incident"]["looks"][-1]["quarantined_count"] >= 1
    assert state["incident"]["attempts"] == [] and live.shop.active_faults


def test_bad_requests_are_refused(client: TestClient) -> None:
    assert client.post("/api/break", json={"kind": "nonsense"}).status_code == 404
    wrong_target = {"kind": "provider_outage", "component": "nowhere"}
    assert client.post("/api/break", json=wrong_target).status_code == 400
    assert client.post("/api/break", json={"kind": "disk_full", "severity": 9}).status_code == 422
    assert client.post("/api/approve").status_code == 409
    assert client.post("/api/decline").status_code == 409
    assert client.post("/api/unknown").status_code == 404
    assert client.put("/api/speed", json={"speed": 99}).status_code == 400
    assert client.get("/api/state", headers={"host": "evil.example"}).status_code == 400


def test_pages_scores_and_reset(client: TestClient, live: Session) -> None:
    assert "Nightshift" in client.get("/").text and client.get("/scores").status_code == 200
    scores = client.get("/api/scores").json()
    assert scores["summary"]["counts"] == scores["old"]["summary"]["counts"]  # the same incidents
    assert scores["published"]["summary"]["all_known"]["top1"]["hits"] == 264  # kept as it was
    assert {r["verdict"] for r in scores["versus"]} >= {"better", "worse"} and scores["looks"] == 1
    assert scores["unlisted"] == [
        "clock_skew", "descriptor_exhaustion", "slow_storage", "connection_quota",
    ]  # fmt: skip
    break_provider(client)
    state = client.post("/api/reset").json()
    assert state["seed"] == 8 and state["injected"] == [] and state["incident"] is None


def test_scores_compare_three_versions_on_the_same_incidents(client: TestClient) -> None:
    scores = client.get("/api/scores").json()
    versions = [scores["old"], scores["previous"], scores]
    assert len({v["commit"] for v in versions}) == 3
    assert len({str(v["summary"]["counts"]) for v in versions}) == 1
    measures = [[r["label"] for r in rows if r["unit"] != "count"]
                for rows in (scores["versus"], scores["versus_v1"])]  # fmt: skip
    assert measures[0] == measures[1]  # the page puts them in one table
    unattended = scores["summary"]["all_known"]["fixed_unattended"]
    assert unattended["value"] == unattended["hits"] / unattended["n"]  # not rounded twice
    kinds = ("bad_deploy", "bad_config")
    fixed = [sum(v["summary"]["per_kind"][k]["fixed"] for k in kinds) for v in versions]
    assert fixed == scores["silent"]["fresh3"]["releases and settings"]["all"]["fixed"]


def test_requests_from_another_site_are_refused(client: TestClient) -> None:
    assert client.post("/api/reset", headers={"origin": "https://evil.example"}).status_code == 403
    assert client.post("/api/reset", headers={"origin": "http://testserver"}).status_code == 200


def test_each_incident_lists_only_its_own_faults(client: TestClient, live: Session) -> None:
    client.post("/api/break", json={"kind": "bad_config", "component": "cart"})
    first = advance(live, lambda i: not i["open"])["incident"]
    for _ in range(30):
        live.advance()
    client.post("/api/break", json={"kind": "bad_deploy", "component": "catalog"})
    second = advance(live, lambda i: i["id"] != first["id"] and i["looks"])
    assert [f["title"] for f in first["truth"]] == ["Bad configuration"]
    assert [f["component"] for f in second["incident"]["truth"]] == ["catalog"]
    assert [p["id"] for p in second["past"]] == [first["id"]]


class FakeModel:
    name = "test model"

    def __init__(self, fails: bool) -> None:
        self.fails = fails

    def reply(self, messages: list[dict], tools: list[dict]) -> dict:
        if self.fails:
            raise ModelError("timed out")
        if not tools:
            return {"content": "# Report\n" + "The card provider was down. " * 5}
        return {"content": json.dumps({"component": "payments", "cause": "provider_outage",
                "reasoning": "Calls to the provider fail.", "evidence_ids": []})}  # fmt: skip


@pytest.mark.parametrize("fails", [False, True])
def test_the_page_says_who_wrote_what(client: TestClient, live: Session, fails: bool) -> None:
    live.model = ModelInvestigator(FakeModel(fails))
    break_provider(client)
    advance(live, lambda i: i["pending"] is not None)
    client.post("/api/approve")
    advance(live, lambda i: not i["open"])
    deadline = time.time() + 5
    while live.written["INC-001"].model is None and time.time() < deadline:
        time.sleep(0.02)
    incident = live.snapshot()["incident"]
    authors = [r["author"] for r in incident["reports"]]
    assert authors == (["built-in rules"] if fails else ["AI model", "built-in rules"])
    assert incident["opinion"]["author"] == authors[0]
    assert ("failed" in incident["reports"][0]["note"]) is fails
