from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
from unittest.mock import patch
from xml.etree import ElementTree

import pytest

from database import Database
from qa.call_harness import (
    ADMIN, APPOINTMENT_REQUEST_REPLY, CALLER, DID, MOCK_MP3, OPERATIONS,
    SCHEDULER, SIGNING_KEY, simulate,
)

SID = "CA-qa-synthetic-0001"
OTHER_SID = "CA-qa-synthetic-0002"
OPERATIONS_ROUTE = "/api/operations"
MAINTENANCE_ROUTE = "/api/maintenance/enforce-call-duration"


def bearer(token):
    return {"Authorization": f"Bearer {token}"}


def xml(response):
    assert response.status_code == 200, response.text
    return ElementTree.fromstring(response.text)


@pytest.fixture
def call(tmp_path):
    with simulate(tmp_path) as harness:
        yield harness


@pytest.fixture
def redis_command(tmp_path):
    socket_path = Path(tmp_path) / "redis.sock"
    cli = shutil.which("redis-cli")
    assert cli, "Install redis-cli to run Redis lifecycle tests"
    redis = subprocess.Popen(
        ["redis-server", "--port", "0", "--unixsocket", str(socket_path), "--unixsocketperm", "700",
         "--save", "", "--appendonly", "no", "--dir", str(tmp_path)],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )

    def command(args):
        result = subprocess.run(
            [cli, "-s", str(socket_path), "--json", *args],
            check=True, capture_output=True, text=True, timeout=3,
        )
        if result.stdout.startswith("error:"):
            raise RuntimeError("Local QA Redis rejected a command")
        return json.loads(result.stdout)

    try:
        for _ in range(60):
            try:
                if command(["PING"]) == "PONG":
                    break
            except subprocess.CalledProcessError:
                if redis.poll() is not None:
                    pytest.fail("Local Redis exited before responding")
            time.sleep(0.05)
        else:
            pytest.fail("Local Redis did not respond")
        yield command
    finally:
        redis.terminate()
        try:
            redis.wait(timeout=5)
        except subprocess.TimeoutExpired:
            redis.kill()
            redis.wait(timeout=5)


ADMIN_ROUTES = [
    ("GET", "/api/assistants"),
    ("GET", "/api/assistants/qa"),
    ("POST", "/api/assistants"),
    ("GET", "/api/templates"),
    ("GET", "/api/calls"),
    ("GET", f"/api/calls/{SID}"),
    ("POST", "/api/calls/dispatch"),
    ("POST", f"/api/calls/{SID}/approve"),
    ("POST", f"/api/calls/{SID}/terminate"),
    ("GET", "/api/receptionist/messages"),
    ("POST", "/api/staging/exercise"),
    ("POST", "/api/simulate/turn"),
    ("GET", "/api/dashboard"),
    ("GET", "/api/voices"),
    ("GET", "/api/cost/calculate"),
]


@pytest.mark.parametrize("method,path", ADMIN_ROUTES)
def test_admin_routes_reject_missing_and_wrong_roles(call, method, path):
    call.module.settings.STAGING = True
    for headers in ({}, bearer("synthetic-wrong-role"), bearer(OPERATIONS), bearer(SCHEDULER)):
        response = call.client.request(method, path, headers=headers, json={} if method == "POST" else None)
        assert response.status_code == 401
    assert not call.actions


def test_authentication_matrix_and_sensitive_health_fields(call):
    for method, route in (("GET", OPERATIONS_ROUTE), ("POST", OPERATIONS_ROUTE + "/pause")):
        for headers in ({}, bearer(ADMIN), bearer(SCHEDULER)):
            assert call.client.request(method, route, headers=headers).status_code == 401
        assert call.client.request(method, route, headers=bearer(OPERATIONS)).status_code == 503
    for headers in ({}, bearer(ADMIN), bearer(OPERATIONS)):
        assert call.client.post(MAINTENANCE_ROUTE, headers=headers).status_code == 401
    assert call.client.post(MAINTENANCE_ROUTE, headers=bearer(SCHEDULER)).status_code == 503

    for endpoint in ("/api/health", "/api/settings"):
        response = call.client.get(endpoint)
        assert response.status_code == 200
        for secret in (ADMIN, OPERATIONS, SCHEDULER, SIGNING_KEY):
            assert secret not in response.text
    for endpoint in ("/api/dashboard", "/api/receptionist/messages"):
        response = call.client.get(endpoint, headers=bearer(ADMIN))
        assert response.status_code == 200
        assert "no-store" in response.headers["Cache-Control"]

    response = call.client.post("/api/calls/dispatch", headers=bearer(ADMIN), json={
        "assistant_id": "tpl_hm_receptionist", "phone_number": CALLER, "provider": "signalwire",
    })
    assert response.status_code == 403
    assert not call.actions


def test_unsigned_callbacks_are_rejected_before_side_effects(call):
    fields = {"CallSid": SID, "From": CALLER, "To": DID,
              "CallStatus": "completed", "CallDuration": "18"}
    for event in ("voice", "gather", "status"):
        assert call.callback(event, authenticated=False, **fields).status_code == 403
    assert call.module.db.get_call(SID) is None
    assert not call.actions


@pytest.mark.parametrize("speech", ["", "   "])
def test_silence_hangs_up_without_model_or_message(call, speech):
    assert xml(call.inbound(SID)).find("Gather") is not None
    assert xml(call.turn(SID, speech)).find("Hangup") is not None
    assert call.end(SID).status_code == 200
    assert call.module.db.list_receptionist_messages() == []
    assert call.actions == []


def test_partial_and_noisy_transcripts_remain_caller_data(call):
    assert xml(call.inbound(SID)).find("Gather") is not None
    inputs = ["I was hoping to ask about", "[background noise] hours, please."]
    for words in inputs:
        assert xml(call.turn(SID, words)).findtext("Gather/Say") == APPOINTMENT_REQUEST_REPLY
    assert call.model_requests[-1][-1] == {"role": "user", "content": inputs[-1]}
    assert {"role": "user", "content": inputs[0]} in call.model_requests[-1][1:-1]
    assert call.end(SID, status="failed").status_code == 200
    assert call.module.db.get_call(SID)["status"] == "failed"


@pytest.mark.parametrize("failure", ["timeout", "rate-limit", "malformed"])
def test_unavailable_model_cannot_claim_booking_or_delivery(call, failure):
    call.failures["llm"] = failure
    assert xml(call.inbound(SID)).find("Gather") is not None
    response = xml(call.turn(SID, "Can you book an appointment tomorrow and email the confirmation?"))
    assert "can't confirm any appointments" in response.findtext("Gather/Say")
    stored = call.module.db.get_call(SID)
    assert not stored.get("extracted_data")
    assert not call.module.db.list_receptionist_messages()
    assert call.actions == ["llm"]


def test_appointment_request_creates_no_confirmation_or_delivery(call):
    assert xml(call.inbound(SID)).find("Gather") is not None
    response = call.turn(SID, "I'd like a Tuesday appointment, please.")
    assert xml(response).findtext("Gather/Say") == APPOINTMENT_REQUEST_REPLY
    assert call.actions == ["llm"]
    assert not call.module.db.get_call(SID).get("extracted_data")


@pytest.mark.parametrize("failure", ["timeout", "rate-limit"])
def test_tts_failure_uses_carrier_speech(tmp_path, failure):
    with simulate(tmp_path, tts=True) as call:
        call.failures["tts"] = failure
        greeting = xml(call.inbound(SID))
        assert greeting.find("Gather/Play") is None
        assert greeting.findtext("Gather/Say")
        assert call.actions == ["tts"]


def test_audio_retry_reuses_synthesis(tmp_path):
    with simulate(tmp_path, tts=True) as call:
        greeting = call.inbound(SID)
        assert greeting.status_code == 200
        for _ in range(2):
            audio = call.audio(greeting.text)
            assert audio.status_code == 200
            assert audio.content == MOCK_MP3
            assert "no-store" in audio.headers["Cache-Control"]
        assert call.actions == ["tts"]


def test_redis_outage_refuses_admission(tmp_path):
    with simulate(tmp_path, hosted=True) as call:
        with patch.object(call.module.db, "_upstash_cmd", side_effect=RuntimeError("Synthetic Redis outage")):
            response = xml(call.inbound(SID))
            assert response.find("Hangup") is not None
            assert response.find("Gather") is None
        assert call.actions == []


def test_concurrent_calls_failed_hangup_and_late_callback(tmp_path, redis_command):
    with simulate(tmp_path, hosted=True) as call:
        db = call.module.db
        with patch.object(db, "_upstash_cmd", side_effect=redis_command):
            redis_command(["SET", db.SCHEDULER_KEY, "1", "EX", "180"])
            with ThreadPoolExecutor(max_workers=2) as executor:
                a, b = executor.map(call.inbound, (SID, OTHER_SID))
            assert sum(xml(response).find("Gather") is not None for response in (a, b)) == 1
            owner = redis_command(["GET", db.ACTIVE_CALL_KEY])
            assert owner in {SID, OTHER_SID}
            assert xml(call.inbound(owner)).find("Gather") is not None
            assert len(db.get_call_transcripts(owner)) == 1

            call.failures["carrier-hangup"] = "timeout"
            now = datetime.now(timezone.utc)
            cap = call.module.settings.MAX_CALL_DURATION_SECONDS
            grace = call.module.settings.STALE_SETTLEMENT_GRACE_SECONDS
            def set_fixture_age(seconds):
                key = f"apex:call:{owner}"
                state = json.loads(redis_command(["GET", key]))
                state["call"]["started_at"] = (now - timedelta(seconds=seconds)).isoformat()
                assert redis_command(["SET", key, json.dumps(state), "XX", "KEEPTTL"]) == "OK"

            set_fixture_age(cap + 5)
            response = call.client.post(MAINTENANCE_ROUTE, headers=bearer(SCHEDULER))
            assert response.status_code == 502
            assert redis_command(["GET", db.ACTIVE_CALL_KEY]) == owner
            assert db.get_call(owner)["status"] == "in-progress"

            set_fixture_age(cap + grace + 5)
            response = call.client.post(MAINTENANCE_ROUTE, headers=bearer(SCHEDULER))
            assert response.status_code == 200, response.text
            assert response.json()["stale_settled"] == 1
            assert redis_command(["GET", db.ACTIVE_CALL_KEY]) is None
            assert db.get_call(owner)["status"] == "stale_unsettled"

            month = now.strftime("apex:spend:%Y-%m")
            assert call.end(owner).json()["settlement"] == "adjusted"
            spend = float(redis_command(["GET", month]))
            with ThreadPoolExecutor(max_workers=4) as executor:
                retries = list(executor.map(call.end, [owner] * 4))
            assert all(response.status_code == 200 for response in retries)
            assert {response.json()["settlement"] for response in retries} == {"already_released"}
            assert float(redis_command(["GET", month])) == spend
            assert db.get_call(owner)["duration_seconds"] == 18
            assert call.actions == ["carrier-hangup"]


def test_staging_limit_refuses_admission_even_when_operator_enables_it(call):
    call.module.settings.STAGING = True
    call.module.settings.STAGING_WEBHOOK_RATE_LIMIT_PER_MINUTE = 2
    for sid in (SID, OTHER_SID):
        assert "does not accept live calls" in xml(call.inbound(sid)).findtext("Say")
    assert "rate limited" in xml(call.inbound(SID)).findtext("Say").lower()
    assert call.module.db.get_call(SID) is None
    assert not call.actions


def test_emergency_and_handoff_in_offline_call_contract(call):
    assert xml(call.inbound(SID)).find("Gather") is not None
    scenarios = [
        ("I think the building is on fire.", "If anyone is in danger, call 911 now."),
        ("Can I speak to a person?", "I can take a message for the team to review."),
    ]
    for caller_words, safe_reply in scenarios:
        call.model_reply = safe_reply
        turn = xml(call.turn(SID, caller_words))
        assert turn.findtext("Gather/Say") == safe_reply
        assert turn.find(".//Dial") is None
    assert call.actions == ["llm", "llm"]


def test_voicemail_is_captured_without_a_model_tool_call(call):
    """The caller's own words survive a hangup when the model never emits a tool.

    Ported from test_mocked_call_flow.py so the assertion is not lost when the
    standalone script is retired.
    """
    assert xml(call.inbound(SID)).find("Gather") is not None
    call.model_reply = "I can take a message for the team to review."
    assert xml(call.turn(SID, "The shipment is at the side door.")).find("Gather") is not None
    assert call.end(SID, duration=45).status_code == 200

    stored = call.module.db.get_call(SID)
    message = stored["extracted_data"]["save_receptionist_message"]
    assert message["capture"] == "voicemail"
    assert "side door" in message["reason"]
    assert message["callback_number"] == CALLER
    assert stored["outcome_status"] == "recorded_for_followup"
    assert stored["duration_seconds"] == 45


def test_cost_estimator_rejects_invalid_parameters(call):
    """Ported from test_audio_retries.py and test_security_regressions.py."""
    route = "/api/cost/calculate"
    assert call.client.get(route).status_code == 401
    assert call.client.get(route, headers=bearer(OPERATIONS)).status_code == 401
    for params in (
        {"calls_count": -1},
        {"duration_seconds": 0},
        {"duration_seconds": 7201},
        {"provider": "unsupported-carrier"},
        {"calls_count": 10001},
    ):
        response = call.client.get(route, headers=bearer(ADMIN), params=params)
        assert response.status_code == 422, (params, response.text)
    assert call.client.get(route, headers=bearer(ADMIN), params={"calls_count": 10}).status_code == 200
    assert not call.actions


def test_tool_json_is_stripped_from_speech_and_history(call):
    """Ported from test_mocked_call_flow.py: the caller must never hear tool JSON,
    and raw tool events must not be fed back to the model as conversation."""
    call.model_reply = (
        "I have the message for the team.\n```json\n"
        '{"tool":"save_receptionist_message","parameters":{"caller_name":"Sam",'
        '"callback_number":"+12025550101","reason":"Dock question","preferred_contact_time":"morning"}}\n```'
    )
    assert xml(call.inbound(SID)).find("Gather") is not None
    spoken = call.turn(SID, "This is Sam. Please call me about the dock.")
    assert "```" not in spoken.text
    speech_text = spoken.text
    assert "save_receptionist_message" not in speech_text
    assert "Dock question" not in speech_text

    stored = call.module.db.get_call(SID)
    assert stored["extracted_data"]["save_receptionist_message"]["caller_name"] == "Sam"
    assert stored["outcome_status"] == "recorded_for_followup"

    history = call.model_requests[-1]
    assert all("Details captured" not in turn["content"] for turn in history)
    assert all(turn["role"] in ("assistant", "user", "system") for turn in history)
    assert any("Harbour" in turn["content"] or turn["content"].startswith("Thank you for calling")
               for turn in history)

    assert call.end(SID).status_code == 200
    messages = call.module.db.list_receptionist_messages()
    assert messages[0]["message"]["caller_name"] == "Sam"


def test_captured_message_survives_carrier_settlement(call):
    """outcome_status must keep advertising follow-up work after the call settles."""
    call.model_reply = (
        "Taking that down.\n```json\n"
        '{"tool":"save_receptionist_message","parameters":{"caller_name":"Ada",'
        '"callback_number":"+12025550101","reason":"Quote please","preferred_contact_time":"any"}}\n```'
    )
    assert xml(call.inbound(SID)).find("Gather") is not None
    assert xml(call.turn(SID, "Could you send a quote?")).find("Gather") is not None
    assert call.end(SID, duration=30).status_code == 200

    stored = call.module.db.get_call(SID)
    assert stored["status"] == "completed"
    assert stored["outcome_status"] == "recorded_for_followup"
    assert stored["extracted_data"]["save_receptionist_message"]["reason"] == "Quote please"


def test_local_terminate_settles_without_contacting_a_carrier(call):
    """Ported from test_mocked_call_flow.py: a local SQLite deployment completes
    the call itself, so it must not make a carrier request."""
    assert xml(call.inbound(SID)).find("Gather") is not None
    with patch.object(call.module.telephony, "terminate_signalwire_call") as terminate:
        response = call.client.post(f"/api/calls/{SID}/terminate", headers=bearer(ADMIN))
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["success"] is True
    assert "cost_breakdown" in body
    assert body["budget_reconciled"] is True
    terminate.assert_not_called()
    assert call.module.db.get_call(SID)["status"] == "completed"


def test_hosted_terminate_only_requests_carrier_hangup(tmp_path, redis_command):
    """A hosted deployment cannot claim completion; it reports a carrier request."""
    with simulate(tmp_path, hosted=True) as call:
        db = call.module.db
        with patch.object(db, "_upstash_cmd", side_effect=redis_command):
            redis_command(["SET", db.SCHEDULER_KEY, "1", "EX", "180"])
            assert xml(call.inbound(SID)).find("Gather") is not None
            with patch.object(call.module.telephony, "terminate_signalwire_call", return_value=True) as terminate:
                response = call.client.post(f"/api/calls/{SID}/terminate", headers=bearer(ADMIN))
            assert response.status_code == 200, response.text
            assert response.json()["termination_requested"] is True
            terminate.assert_called_once_with(SID)
            # The carrier callback owns the final state; nothing was faked as completed.
            assert call.module.db.get_call(SID)["status"] == "in-progress"


def test_sqlite_keeps_synchronous_durability():
    """Ported from test_safe_fallbacks.py: local durability must not be traded for speed."""
    directory = tempfile.mkdtemp()
    try:
        database = Database(os.path.join(directory, "durability.db"))
        with database.get_connection() as connection:
            assert connection.execute("PRAGMA synchronous").fetchone()[0] >= 1
            assert connection.execute("PRAGMA journal_mode").fetchone()[0].lower() == "wal"
    finally:
        shutil.rmtree(directory, ignore_errors=True)


def test_durable_state_creation_fails_closed():
    """Ported from test_safe_fallbacks.py: a rejected SET NX must raise, not proceed."""
    from config import settings
    database = object.__new__(Database)
    with patch.object(database, "_upstash_cmd", return_value=None), \
         patch.object(settings, "UPSTASH_REDIS_REST_URL", "https://qa-redis.invalid"), \
         patch.object(settings, "UPSTASH_REDIS_REST_TOKEN", "synthetic"):
        try:
            database.save_durable_call_state(SID, {"call": {"id": SID}, "transcripts": []})
        except RuntimeError:
            pass
        else:
            raise AssertionError("A rejected durable-state write must fail closed")


def test_production_forces_webhook_signature_enforcement():
    """Ported from test_safe_fallbacks.py: an insecure override must be ignored on a hosted runtime."""
    with patch.dict(os.environ, {"VERCEL": "1", "ENFORCE_WEBHOOK_SIGNATURE": "false"}, clear=False):
        from config import AppSettings
        assert AppSettings().ENFORCE_WEBHOOK_SIGNATURE is True
    with patch.dict(os.environ, {"CLOUDFLARE_WORKERS": "1", "ENFORCE_WEBHOOK_SIGNATURE": "false"}, clear=False):
        from config import AppSettings
        assert AppSettings().ENFORCE_WEBHOOK_SIGNATURE is True
