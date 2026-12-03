"""
AI Voice Engine: Orchestrates Hugging Face Inference Providers Router (router.huggingface.co/v1/chat/completions)
and ElevenLabs TTS (eleven_turbo_v2_5).
Zero conversation text is ever placed in URLs.
"""
import re
import json
import time
import urllib.request
import urllib.error
from typing import Dict, Any, List, Optional, Tuple
from config import install_live_settings

settings = install_live_settings()

class VoiceEngine:
    def __init__(self, hf_token: str = None, elevenlabs_key: str = None):
        self.hf_token = hf_token or settings.HUGGINGFACE_API_KEY
        self.elevenlabs_key = elevenlabs_key or settings.ELEVENLABS_API_KEY
        self.hf_router_url = settings.HUGGINGFACE_ROUTER_URL
        self.hf_model = settings.HUGGINGFACE_LLM_MODEL

    @staticmethod
    def render_prompt(template_str: str, variables: Dict[str, Any]) -> str:
        """Interpolates dynamic {{variable}} tags safely."""
        result = template_str
        for key, val in (variables or {}).items():
            pattern = re.compile(r"\{\{\s*" + re.escape(key) + r"\s*\}\}")
            result = pattern.sub(str(val), result)
        return result

    def generate_chat_response(
        self,
        system_prompt: str,
        conversation_history: List[Dict[str, str]],
        new_human_input: str,
        temperature: float = 0.4,
        tools: Optional[List[Dict[str, Any]]] = None
    ) -> Dict[str, Any]:
        """
        Generates assistant response using Hugging Face's current supported
        OpenAI-compatible router endpoint: https://router.huggingface.co/v1/chat/completions
        with model meta-llama/Llama-3.1-8B-Instruct.
        """
        start_time = time.time()
        
        messages = [{"role": "system", "content": system_prompt}]
        for turn in conversation_history:
            messages.append({"role": turn["role"], "content": turn["content"]})
        messages.append({"role": "user", "content": new_human_input})

        tool_definitions = {tool["name"]: tool for tool in tools or [] if tool.get("name")}
        if tool_definitions:
            tool_guide = "\n\nAVAILABLE TOOLS:\n"
            for name, tool in tool_definitions.items():
                parameters = json.dumps(tool.get("parameters", {}))
                tool_guide += f"- {name}: {tool.get('description')} Parameters: {parameters}\n"
            tool_guide += "If you have accomplished a milestone or acquired finalized details, emit a JSON block on a new line: ```json {\"tool\": \"tool_name\", \"parameters\": {...}} ```"
            messages[0]["content"] += tool_guide

        response_text = ""

        if self.hf_token and self.hf_token.strip():
            payload = json.dumps({
                "model": self.hf_model,
                "messages": messages,
                "max_tokens": 120,
                "temperature": temperature,
                "stream": False
            }).encode("utf-8")
            req = urllib.request.Request(
                self.hf_router_url,
                data=payload,
                headers={
                    "Authorization": f"Bearer {self.hf_token}",
                    "Content-Type": "application/json"
                },
                method="POST"
            )
            try:
                with urllib.request.urlopen(req, timeout=settings.HTTP_UPSTREAM_TIMEOUT_SECONDS) as resp:
                    if resp.status == 200:
                        data = json.loads(resp.read().decode("utf-8"))
                        choices = data.get("choices", [])
                        if choices and isinstance(choices, list):
                            content = choices[0].get("message", {}).get("content")
                            if isinstance(content, str):
                                response_text = content
            except Exception as e:
                print(f"[VoiceEngine] HF Router notice: {e}")

        if not response_text:
            response_text, _ = self._heuristic_fallback_response(
                system_prompt, messages, new_human_input, tools
            )

        latency_ms = int((time.time() - start_time) * 1000)
        response_text, detected_tool = self.parse_tool_response(response_text, tools)
        return {
            "text": response_text,
            "latency_ms": latency_ms,
            "tool_call": detected_tool
        }

    def parse_tool_response(self, response_text: str, tools: Optional[List[Dict[str, Any]]] = None) -> Tuple[str, Optional[Dict[str, Any]]]:
        """Strip one tool JSON block from spoken text. Does not call a provider."""
        tool_definitions = {tool["name"]: tool for tool in tools or [] if tool.get("name")}
        detected_tool = None
        tool_blocks = re.compile(r"```json\b(.*?)```", re.DOTALL | re.IGNORECASE)
        matches = list(tool_blocks.finditer(response_text or ""))
        if matches:
            response_text = tool_blocks.sub("", response_text).strip()
        if len(matches) == 1:
            try:
                candidate = json.loads(matches[0].group(1))
            except json.JSONDecodeError:
                candidate = None
            if isinstance(candidate, dict):
                name = candidate.get("tool")
                parameters = candidate.get("parameters", candidate.get("args"))
                if isinstance(name, str) and name in tool_definitions and isinstance(parameters, dict):
                    schema = tool_definitions[name].get("parameters") or {}
                    captured = {key: value for key, value in parameters.items() if key in schema}
                    if captured:
                        detected_tool = {"tool": name, "parameters": captured}
        if not (response_text or "").strip():
            response_text = "Is there anything else I can help you with?"
        return response_text.strip(), detected_tool

    def _heuristic_fallback_response(
        self,
        system_prompt: str,
        messages: List[Dict[str, str]],
        human_input: str,
        tools: Optional[List[Dict[str, Any]]]
    ) -> Tuple[str, Optional[Dict[str, Any]]]:
        """Fail safely without inventing bookings, order numbers or negotiated terms.

        When the AI provider is unavailable, no transactional details may be
        asserted and no extraction tool should be fired.
        """
        return (
            "I'm sorry, my automated assistant service is temporarily unavailable. "
            "I can't confirm any appointments, orders or account changes. "
            "Please try again later or contact the business directly.",
            None,
        )

    def synthesize_speech_elevenlabs(
        self,
        text: str,
        voice_id: Optional[str] = None,
        stability: float = 0.5,
        similarity_boost: float = 0.75,
        usage=None,
        call_id: Optional[str] = None,
    ) -> Optional[bytes]:
        """Synthesize speech. Returns None on any failure.

        usage/call_id: when provided, the character count is recorded BEFORE the request
        is sent. A provider can bill a synthesis whose response fails or times out, so
        recording after a success would undercount exactly the cases that cost money.
        Every attempt records, so a retry increments again -- a retry is billable too.
        """
        if not self.elevenlabs_key or not self.elevenlabs_key.strip():
            return None

        if usage is not None and call_id:
            try:
                if not usage.record_tts_dispatch(call_id, len(text)):
                    return None
            except Exception:
                # A billable request without an accounting record defeats the reserve.
                # The caller falls back to carrier speech when synthesis returns None.
                print("[Apex] TTS usage accounting unavailable; refusing dispatch")
                return None

        voice = voice_id or settings.ELEVENLABS_DEFAULT_VOICE_ID
        url = f"https://api.elevenlabs.io/v1/text-to-speech/{voice}"
        payload = json.dumps({
            "text": text,
            "model_id": settings.ELEVENLABS_MODEL_ID,
            "voice_settings": {
                "stability": stability,
                "similarity_boost": similarity_boost,
                "use_speaker_boost": True
            }
        }).encode("utf-8")
        req = urllib.request.Request(
            url,
            data=payload,
            headers={
                "xi-api-key": self.elevenlabs_key,
                "Content-Type": "application/json",
                "Accept": "audio/mpeg"
            },
            method="POST"
        )
        try:
            with urllib.request.urlopen(req, timeout=settings.HTTP_UPSTREAM_TIMEOUT_SECONDS) as resp:
                if resp.status == 200:
                    return resp.read()
        except Exception as e:
            print(f"[ElevenLabs TTS Exception] {e}")
        return None

    def list_elevenlabs_voices(self) -> List[Dict[str, Any]]:
        if not self.elevenlabs_key or not self.elevenlabs_key.strip():
            return [
                {"voice_id": "21m00Tcm4TlvDq8ikWAM", "name": "Rachel (Calm & Professional)", "category": "premade"},
                {"voice_id": "pNInz6obpgDQGcFmaJgB", "name": "Adam (Deep & Confident)", "category": "premade"},
                {"voice_id": "TxGEqnHWrfWFTfGW9XjX", "name": "Josh (Warm & Articulate)", "category": "premade"},
                {"voice_id": "ErXwobaYiN019PkySvjV", "name": "Antoni (Engaging & Friendly)", "category": "premade"},
                {"voice_id": "EXAVITQu4vr4xnSDxMaL", "name": "Bella (Youthful & Clear)", "category": "premade"}
            ]

        url = "https://api.elevenlabs.io/v1/voices"
        req = urllib.request.Request(url, headers={"xi-api-key": self.elevenlabs_key})
        try:
            with urllib.request.urlopen(req, timeout=4.0) as resp:
                if resp.status == 200:
                    voices = json.loads(resp.read().decode("utf-8")).get("voices", [])
                    return [
                        {
                            "voice_id": v["voice_id"],
                            "name": v["name"],
                            "category": v.get("category", "custom"),
                            "preview_url": v.get("preview_url")
                        }
                        for v in voices
                    ]
        except Exception as e:
            print(f"[ElevenLabs Voice List Exception] {e}")
            
        return [
            {"voice_id": "21m00Tcm4TlvDq8ikWAM", "name": "Rachel (Default)", "category": "premade"},
            {"voice_id": "TxGEqnHWrfWFTfGW9XjX", "name": "Josh (Default)", "category": "premade"}
        ]

    # Rates are USD per call-minute, reconciled against voice/cost_model.json and the
    # providers' actual billing units. The previous values understated every line
    # (TTS worst, 5.1x) because they were per-minute guesses where the vendor bills
    # per character. See tests/test_cost_model_reconciliation.py for the derivation.
    #
    # The audited all-in figure is 0.135 CAD/min = 0.0993 USD/min at 1.36.
    # These rates are deliberately the audited figures, not a conservative uplift:
    # the reservation layer adds its own headroom (see RESERVE_SAFETY_FACTOR).
    RATE_TELEPHONY_SIGNALWIRE_USD = 0.0066      # $0.0066/min inbound, confirmed list price
    RATE_TELEPHONY_OTHER_USD = 0.003
    RATE_STT_USD = 0.01118                      # 0.0152 CAD/min audited allowance / 1.36
    RATE_LLM_USD = 0.005                        # 0.015 USD per 3-min call / 3
    # ElevenLabs bills USD per 1000 CHARS, not per minute. 0.18 USD/kchar x 425
    # chars/min = 0.0765 USD/min, which is 0.104 CAD/min - the audit figure.
    ELEVENLABS_USD_PER_1000_CHARS = 0.18
    CHARS_PER_CALL_MINUTE = 425
    RATE_TTS_FALLBACK_USD = 0.001
    # Multiplier applied when computing the amount to RESERVE at admission. Settlement
    # books the measured cost, so a reservation that is too high is refunded, while one
    # that is too low silently overspends the cap.
    #
    # IMPORTANT: this is a margin over an AVERAGE estimate, not a ceiling. It cannot by
    # itself bound the worst case, because TTS cost scales with characters spoken and
    # nothing caps those. Use calculate_call_cost_ceiling() for the reserve, which uses
    # the per-call character bound and the high chars/minute figure.
    RESERVE_SAFETY_FACTOR = 1.25

    @staticmethod
    def calculate_call_cost_ceiling(duration_seconds: int, provider: str = "signalwire",
                                   tts_provider: str = "elevenlabs",
                                   fx_buffer: bool = True) -> Dict[str, float]:
        """Upper bound on what a call of this duration can possibly cost.

        Unlike calculate_call_cost, this uses the MAXIMUM characters per minute and caps
        TTS characters at MAX_TTS_CHARS_PER_CALL. That makes it a true bound: no plausible
        caller behaviour can exceed it, so it is safe to withhold as a reservation.

        The two figures are deliberately different. The expected charge drives estimates
        and reporting; the ceiling drives reservation. Using the average for reservation
        is what allowed real spend to run past the approved cap.

        fx_buffer: when True (default) the bound is multiplied by an FX/rounding buffer.
        The FX rate is an ASSUMPTION, not a guaranteed maximum, so a ceiling that ignored
        drift would stop being a ceiling the moment the rate moved. The buffer is
        deliberately small (see FX_BUFFER_FACTOR) because it is applied on top of an
        already-worst-case character count, not on top of an average.
        """
        from config import settings
        minutes = max(duration_seconds / 60.0, 0.1)
        chars = min(minutes * settings.MAX_TTS_CHARS_PER_MINUTE,
                    settings.MAX_TTS_CHARS_PER_CALL)
        if tts_provider == "elevenlabs":
            tts_total = VoiceEngine.ELEVENLABS_USD_PER_1000_CHARS / 1000.0 * chars
        else:
            tts_total = minutes * VoiceEngine.RATE_TTS_FALLBACK_USD
        other = (VoiceEngine.RATE_TELEPHONY_SIGNALWIRE_USD
                 if provider == "signalwire" else VoiceEngine.RATE_TELEPHONY_OTHER_USD)
        other += VoiceEngine.RATE_STT_USD + VoiceEngine.RATE_LLM_USD
        total = minutes * other + tts_total
        if fx_buffer:
            total *= VoiceEngine.FX_BUFFER_FACTOR
        total = round(total, 4)
        return {
            "minutes": round(minutes, 2),
            "chars_bounded": round(chars, 1),
            "cost_tts_max": round(tts_total, 4),
            "cost_total_max": total,
        }

    # Buffers applied when the ceiling must survive assumptions rather than facts.
    #
    # FX_BUFFER_FACTOR covers the FX rate being an assumption (1.40 is a projection, not
    # a guarantee) plus provider billing increments (ElevenLabs bills per 1000 chars in
    # 1-char granularity; SignalWire bills per minute rounded up). 8% is chosen so the
    # ceiling still holds if the CAD weakens materially further, without inflating the
    # reserve enough to make calls unaffordable.
    FX_BUFFER_FACTOR = 1.08

    @staticmethod
    def max_duration_that_fits(budget_usd: float, provider: str = "signalwire") -> int:
        """Largest whole-second duration whose CEILING fits the budget.

        Returns 0 when even one second cannot be reserved, which callers must treat as
        "refuse admission" rather than "clamp". This is the preferred control: shape the
        maximum exposure to the budget, instead of pretending a larger exposure fits.
        """
        if budget_usd is None or not (budget_usd > 0):
            return 0
        lo, hi = 0, 3600
        # Ceiling is monotonic in duration, so binary search is exact and cheap.
        while lo < hi:
            mid = (lo + hi + 1) // 2
            if VoiceEngine.calculate_call_cost_ceiling(mid, provider=provider)["cost_total_max"] <= budget_usd:
                lo = mid
            else:
                hi = mid - 1
        return lo

    @staticmethod
    def calculate_call_cost(duration_seconds: int, provider: str = "signalwire", tts_provider: str = "elevenlabs") -> Dict[str, float]:
        minutes = max(duration_seconds / 60.0, 0.1)
        telephony_rate = (VoiceEngine.RATE_TELEPHONY_SIGNALWIRE_USD
                          if provider == "signalwire" else VoiceEngine.RATE_TELEPHONY_OTHER_USD)
        stt_rate = VoiceEngine.RATE_STT_USD
        llm_rate = VoiceEngine.RATE_LLM_USD
        if tts_provider == "elevenlabs":
            tts_rate = (VoiceEngine.ELEVENLABS_USD_PER_1000_CHARS
                        / 1000.0 * VoiceEngine.CHARS_PER_CALL_MINUTE)
        else:
            tts_rate = VoiceEngine.RATE_TTS_FALLBACK_USD

        total_per_min = telephony_rate + stt_rate + llm_rate + tts_rate
        bland_rate_per_min = 0.12
        
        cost_telephony = round(minutes * telephony_rate, 4)
        cost_stt = round(minutes * stt_rate, 4)
        cost_llm = round(minutes * llm_rate, 4)
        cost_tts = round(minutes * tts_rate, 4)
        cost_total = round(minutes * total_per_min, 4)
        bland_equivalent = round(minutes * bland_rate_per_min, 4)
        savings = round(bland_equivalent - cost_total, 4)
        savings_percentage = round((savings / bland_equivalent) * 100, 1) if bland_equivalent > 0 else 0

        return {
            "minutes": round(minutes, 2),
            "cost_telephony": cost_telephony,
            "cost_stt": cost_stt,
            "cost_llm": cost_llm,
            "cost_tts": cost_tts,
            "cost_total": cost_total,
            "bland_equivalent": bland_equivalent,
            "savings": savings,
            "savings_percentage": savings_percentage
        }
