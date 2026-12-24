"""Worker provider selection with explicit opt-in and no automatic fallback."""
from ..config import Settings
from ..registry import create


def create_worker_asr(settings: Settings):
    if settings.asr_provider == "whisper":
        return create("asr", "whisper", model=settings.whisper_model, diarization=settings.diarization,
                      diarization_model=settings.diarization_model, hf_token=settings.hf_token)
    if settings.asr_provider in {"direct_ct2", "native_ct2_long", "native_ct2_full", "native_ct2_diarized"}:
        return create("asr", settings.asr_provider, socket_path=settings.direct_ct2_socket, diarization=settings.diarization)
    raise ValueError("unknown CALLSIGHT_ASR_PROVIDER")
