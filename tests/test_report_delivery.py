"""The full Markdown report must outlive the Cloud Run container, and Slack must link to it."""

from review_reporter import cli, notify, store


class _FakeStorage:
    """Stands in for google.cloud.storage.Client; records uploads instead of sending them."""

    uploads: dict[str, str] = {}

    def bucket(self, name):
        return self

    def blob(self, name):
        self._name = name
        return self

    def upload_from_filename(self, filename, content_type=None):
        with open(filename) as f:
            _FakeStorage.uploads[self._name] = f.read()


def _run_report(tmp_path, monkeypatch, sample_reviews, bucket):
    monkeypatch.setattr(cli, "ROOT", tmp_path)
    monkeypatch.setenv("DB_PATH", str(tmp_path / "t.duckdb"))
    monkeypatch.setenv("LLM_PROVIDER", "fake")
    monkeypatch.setenv("SUMMARY_MODEL", "")
    monkeypatch.setenv("GCS_BUCKET", bucket)
    monkeypatch.setattr("google.cloud.storage.Client", _FakeStorage)
    _FakeStorage.uploads = {}
    posted = []
    monkeypatch.setattr(notify, "post_to_slack",
                        lambda md, footer="": posted.append(footer) or True)
    con = store.connect(tmp_path / "t.duckdb")
    store.insert_reviews(con, sample_reviews)
    con.close()
    cli.main(["classify"])
    cli.main(["report", "--slack"])
    return posted


def test_report_is_uploaded_and_linked_from_slack(tmp_path, monkeypatch, sample_reviews):
    posted = _run_report(tmp_path, monkeypatch, sample_reviews, bucket="my-bucket")
    (name, body), = _FakeStorage.uploads.items()
    assert name.startswith("reports/report_") and "Weekly review report" in body
    assert "storage/browser/_details/my-bucket/reports/report_" in posted[0]


def test_without_bucket_slack_points_to_the_local_file(tmp_path, monkeypatch, sample_reviews):
    posted = _run_report(tmp_path, monkeypatch, sample_reviews, bucket="")
    assert _FakeStorage.uploads == {}
    assert "`reports/report_" in posted[0]


def test_slack_footer_survives_truncation(monkeypatch):
    sent = {}

    class _Resp:
        def raise_for_status(self):
            pass

    monkeypatch.setattr(notify.requests, "post",
                        lambda url, json, timeout: sent.update(json) or _Resp())
    notify.post_to_slack("x" * 10_000, webhook="https://example.invalid", footer="LINK")
    assert sent["text"].endswith("LINK") and "(truncated)" in sent["text"]


def test_slack_shows_list_items_as_bullets():
    text = notify.to_slack_mrkdwn("## Key findings\n\n- Crashes on launch — “a - b”\n- Login fails")
    assert text == "*Key findings*\n\n• Crashes on launch — “a - b”\n• Login fails"
