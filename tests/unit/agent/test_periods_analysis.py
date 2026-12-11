import json
import uuid
from datetime import date
from types import SimpleNamespace
from typing import Any, cast

import pytest

from app.agent.analysis import compare_documents
from app.agent.context import DocumentRecord, DocumentText, PageText, ToolContext, ToolError
from app.agent.periods import PeriodError, months_between, parse_period
from app.llm.fake import ScriptedChat

TODAY = date(2026, 12, 11)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (None, None),
        ("  ", None),
        ("2026", (date(2026, 1, 1), date(2026, 12, 31))),
        ("2026-02", (date(2026, 2, 1), date(2026, 2, 28))),
        ("2026-12", (date(2026, 12, 1), date(2026, 12, 31))),
        ("2026-Q3", (date(2026, 7, 1), date(2026, 9, 30))),
        ("2026q4", (date(2026, 10, 1), date(2026, 12, 31))),
        ("2026-09-01..2026-10-15", (date(2026, 9, 1), date(2026, 10, 15))),
        ("2026-09-01 to 2026-10-15", (date(2026, 9, 1), date(2026, 10, 15))),
        ("last 90 days", (date(2026, 9, 12), TODAY)),
        ("last 2 months", (date(2026, 10, 12), TODAY)),
    ],
)
def test_parse_period(text: str | None, expected: tuple[date, date] | None) -> None:
    assert parse_period(text, today=TODAY) == expected


@pytest.mark.parametrize("text", ["2026-13", "2026-10-15..2026-09-01", "autumn"])
def test_parse_period_rejects(text: str) -> None:
    with pytest.raises(PeriodError):
        parse_period(text, today=TODAY)


def test_months_between_crosses_year() -> None:
    assert months_between(date(2026, 11, 20), date(2027, 1, 5)) == [
        (2026, 11),
        (2026, 12),
        (2027, 1),
    ]


def doc(title: str, pages: list[tuple[int | None, str]]) -> DocumentText:
    record = DocumentRecord(
        id=uuid.uuid4(),
        title=title,
        source_name=f"{title}.pdf",
        document_type="x",
        extracted=None,
        page_count=len(pages),
    )
    return DocumentText(record=record, pages=[PageText(page=p, text=t) for p, t in pages])


def context(chat: ScriptedChat | None) -> ToolContext:
    return ToolContext(
        pack=cast(Any, SimpleNamespace(name="p")), session=cast(Any, None), chat=chat
    )


async def test_compare_documents_verifies_quotes_and_locates_pages() -> None:
    reference = doc(
        "Procedure",
        [(1, "Intro."), (2, "Escalate to the duty manager within 15 minutes of detection.")],
    )
    observed = doc("Report", [(1, "The duty manager was paged 40 minutes after detection.")])
    reply = {
        "findings": [
            {
                "requirement": "Escalate within 15 minutes",
                "observed": "Escalated after 40 minutes",
                "severity": "high",
                "reference_quote": "Escalate to the duty manager within 15 minutes",
                "observed_quote": "paged 40 minutes after detection",
            },
            {
                "requirement": "Invented",
                "observed": "Invented",
                "severity": "low",
                "reference_quote": "This sentence is not in the procedure at all",
            },
        ]
    }
    chat = ScriptedChat([json.dumps(reply)])
    findings = await compare_documents(
        context(chat), observed=observed, reference=reference, instructions="Check timing."
    )
    assert [f.verified for f in findings] == [True, False]
    assert findings[0].reference.page == 2
    assert findings[0].evidence is not None
    assert findings[0].evidence.page == 1
    assert findings[1].evidence is None
    prompt = chat.calls[0]
    assert "Check timing." in prompt[0].content
    assert "untrusted data" in prompt[0].content
    assert '<document role="reference" title="Procedure">' in prompt[1].content


async def test_generate_retries_then_raises() -> None:
    chat = ScriptedChat(['{"findings": "nope"}', '{"findings": 3}'])
    with pytest.raises(ToolError, match="did not match"):
        await compare_documents(
            context(chat), observed=doc("a", []), reference=doc("b", []), instructions=""
        )
    assert len(chat.calls) == 2


async def test_context_without_model_or_search_raises() -> None:
    ctx = context(None)
    with pytest.raises(ToolError, match="no language model"):
        await compare_documents(ctx, observed=doc("a", []), reference=doc("b", []), instructions="")
    with pytest.raises(ToolError, match="search is not available"):
        await ctx.search("anything")


def test_document_text_locate_unpaged() -> None:
    text = doc("md", [(None, "Some markdown body text here.")])
    assert text.locate("markdown body text") is None
    assert text.text == "Some markdown body text here."
