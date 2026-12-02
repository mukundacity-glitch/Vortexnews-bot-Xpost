from datetime import datetime, timezone
import pytest
from src.official_top100_transfers import collect


def test_observed_counts_not_votes():
    now=datetime.now(timezone.utc)
    bootstrap={"events":[{"id":1,"deadline_time":"2020-01-01T00:00:00Z"}],
               "elements":[{"id":i,"code":i+100,"team":1,"web_name":str(i)} for i in range(1,17)],
               "teams":[{"id":1,"short_name":"ARS"}]}
    def fetch(path,params=None):
        if path=="bootstrap-static/":
            return bootstrap
        if "standings" in path:
            start=(params["page_standings"]-1)*50
            return {"standings":{"results":[{"entry":i} for i in range(start+1,start+51)]}}
        if path.endswith("/picks/"):
            return {"picks":[{"element":i} for i in range(1,16)]}
        return [{"event":1,"element_in":1,"element_out":16}]*2
    result=collect(bootstrap,now,fetch=fetch)
    assert result["sample"]==100
    assert result["bought"][0]["managers"]==100
    assert result["sold"][0]["managers"]==100
    assert result["mode"]=="observed_manager_behaviour"
    assert "expert_count" not in result
    def incomplete(path,params=None):
        return {"standings":{"results":[]}}
    with pytest.raises(ValueError,match="Incomplete standings"):
        collect(bootstrap,now,fetch=incomplete)
