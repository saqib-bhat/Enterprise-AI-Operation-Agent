from app.agent.query_spec import QuerySpec
from app.tools.data_analysis_tool import trend


def test_trend_gives_each_month_and_its_change():
    result = trend(QuerySpec.model_validate({"metrics": ["revenue"], "group_by": ["month"]}))

    assert result["success"] is True
    rows = {row["month"]: row for row in result["data"]}
    assert len(rows) == 24
    assert rows["2025-01"]["percent_change"] is None
    assert round(rows["2025-07"]["revenue"], 2) == 238493.09
    assert round(rows["2025-07"]["percent_change"], 2) == 7.49
