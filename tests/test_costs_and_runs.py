"""Cost tracking: per-model prices, honest 'n/a' for unpriced models, run duration."""

import pytest

from review_reporter.llm import LLMResult, provider_for


def test_each_model_is_priced_with_its_own_rate():
    cheap = LLMResult("", "claude-haiku-5-5", 1_000_000, 1_000_000, 0.0)
    strong = LLMResult("", "claude-opus-5-5", 1_000_000, 1_000_000, 0.0)
    assert cheap.cost_usd == pytest.approx(0.10 + 0.50)
    assert strong.cost_usd == pytest.approx(4.00 + 20.00)


def test_unpriced_model_has_no_cost_instead_of_zero():
    assert LLMResult("", "some-unlisted-model", 10, 10, 0.0).cost_usd is None


def test_summary_model_can_use_a_different_provider(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "gemini")
    assert provider_for("claude-opus-5-5") == "anthropic"
    assert provider_for("gemini-x") == "gemini"
    assert provider_for(None) == "gemini"


def test_cli_records_run_duration_and_costs(tmp_path, monkeypatch, capsys, sample_reviews):
    from review_reporter import cli, store

    db = tmp_path / "cli.duckdb"
    monkeypatch.setenv("DB_PATH", str(db))
    monkeypatch.setenv("LLM_PROVIDER", "fake")
    con = store.connect(db)
    store.insert_reviews(con, sample_reviews)
    con.close()

    cli.main(["classify"])
    cli.main(["costs"])
    out = capsys.readouterr().out
    assert "classify" in out and "0.0000" in out  # fake model is priced at $0, not n/a

    con = store.connect(db)
    (cmd, dur, ok), = con.execute("SELECT command, duration_s, ok FROM runs").fetchall()
    con.close()
    assert cmd == "classify" and ok and dur is not None and dur >= 0


def test_gemini_counts_thinking_tokens_and_strips_models_prefix(monkeypatch):
    """Gemini reports thinking tokens separately from the answer, but bills them as output."""
    from types import SimpleNamespace

    from review_reporter.llm import GeminiClient

    usage = SimpleNamespace(prompt_token_count=100, candidates_token_count=40,
                            thoughts_token_count=500)
    fake_models = SimpleNamespace(
        generate_content=lambda **kw: SimpleNamespace(text="{}", usage_metadata=usage))
    monkeypatch.setattr("google.genai.Client",
                        lambda **kw: SimpleNamespace(models=fake_models))

    client = GeminiClient("models/gemini-test")
    assert client.model == "gemini-test"
    res = client.complete_json("sys", "user")
    assert (res.input_tokens, res.output_tokens) == (100, 540)


def test_anthropic_client_without_key_fails_at_startup(monkeypatch):
    """A missing key should stop the run once with a clear message, not fail every batch."""
    import pytest

    from review_reporter.llm import AnthropicClient

    monkeypatch.setenv("ANTHROPIC_API_KEY", "")
    with pytest.raises(RuntimeError, match="ANTHROPIC_API_KEY"):
        AnthropicClient("claude-haiku-5-5")
