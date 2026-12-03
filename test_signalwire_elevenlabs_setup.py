"""Check ElevenLabs request and purchased SignalWire number without external calls.

Converted from a module-level assert script. As import-time asserts it ran whenever
pytest collected the file, so it inherited whatever config a sibling module had left
behind (test_tenancy_flag.py sets RECEPTIONIST_ENABLED=true to exercise the voice
path) and failed collection for an unrelated reason. A test function that reloads
config from a clean environment is independent of collection order.
"""
import json
import os
import importlib
from unittest.mock import patch
from telephony import TelephonyGateway
from voice_engine import VoiceEngine


def test_purchased_number_voice_request_and_opaque_clip():
    # Pin every value this test asserts on. Sibling modules mutate these env vars at
    # import time (test_tenancy_flag.py points SIGNALWIRE_PHONE_NUMBER at its own DID),
    # so setting only two of them left the rest inherited and the asserts failed for
    # a reason unrelated to what is being tested.
    os.environ.update({
        "RECEPTIONIST_ENABLED": "false",
        "APEX_ENVIRONMENT": "local",
        "SIGNALWIRE_PHONE_NUMBER": "+12267732234",
        "SIGNALWIRE_PHONE_NUMBER_ID": "8f935d8b-bd61-457b-b421-edddfef247ea",
        "ELEVENLABS_DEFAULT_VOICE_ID": "21m00Tcm4TlvDq8ikWAM",
    })
    import config as config_module
    importlib.reload(config_module)
    settings = config_module.settings

    assert settings.SIGNALWIRE_PHONE_NUMBER == "+12267732234"
    assert settings.SIGNALWIRE_PHONE_NUMBER_ID == "8f935d8b-bd61-457b-b421-edddfef247ea"
    assert settings.ELEVENLABS_DEFAULT_VOICE_ID == "21m00Tcm4TlvDq8ikWAM"
    assert settings.RECEPTIONIST_ENABLED is False
    engine = VoiceEngine(hf_token="test-hf",elevenlabs_key="test-elevenlabs")
    class Response:
        status=200
        def __enter__(self):return self
        def __exit__(self,*args):return False
        def read(self):return b"FAKE_MP3_DATA"
    def fake_urlopen(req, timeout=0):
        assert req.get_method()=="POST"
        assert req.full_url=="https://api.elevenlabs.io/v1/text-to-speech/21m00Tcm4TlvDq8ikWAM"
        assert req.get_header("Xi-api-key")=="test-elevenlabs"
        body=json.loads(req.data)
        assert body["model_id"]=="eleven_turbo_v2_5"
        assert body["text"]=="Thank you for calling Harbour and Main."
        return Response()
    with patch("urllib.request.urlopen",fake_urlopen):
        assert engine.synthesize_speech_elevenlabs("Thank you for calling Harbour and Main.")==b"FAKE_MP3_DATA"
    cxml=TelephonyGateway(public_url="https://apex.harbourandmain.com").build_signalwire_cxml_gather(
        "sample-callsid","tpl_hm_receptionist","Hello",clip_id="opaque-clip"
    )
    assert "https://apex.harbourandmain.com/api/tts/clip/opaque-clip.mp3" in cxml
    assert "/webhooks/signalwire/gather?" in cxml
    assert "&amp;assistant_id" in cxml
