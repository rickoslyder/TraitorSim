from src.traitorsim.core.config import DEFAULT_GEMINI_MODEL, GameConfig


def test_gemini_model_env_override(monkeypatch):
    monkeypatch.delenv("TRAITORSIM_GEMINI_MODEL", raising=False)
    assert GameConfig().gemini_model == DEFAULT_GEMINI_MODEL
    monkeypatch.setenv("TRAITORSIM_GEMINI_MODEL", "gemini-4-hydrogen")
    assert GameConfig().gemini_model == "gemini-4-hydrogen"
    assert GameConfig(gemini_model="x").gemini_model == "x"
