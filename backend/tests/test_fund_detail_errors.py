from unittest.mock import patch

import pytest
from fastapi import HTTPException

from api.fund import get_fund
from services import fund_service


@pytest.mark.parametrize(
    "error, expected_status",
    [
        (ValueError("基金 000001 不存在"), 404),
        (ValueError("未找到基金：000001"), 404),
        (ValueError("Fund not found: 000001"), 404),
        (ValueError("净值数据为空"), 503),
        (ValueError("基金 000001 净值数据不足"), 503),
        (ValueError("未找到基金净值数据"), 503),
        (ValueError("NAV history not found"), 503),
        (fund_service.FundListUnavailableError("基金列表不可用"), 503),
        (TimeoutError("akshare call fetch timeout after 3s"), 503),
    ],
)
def test_get_fund_distinguishes_missing_fund_from_unavailable_data(error, expected_status):
    with patch.object(fund_service, "get_by_code", side_effect=error):
        with pytest.raises(HTTPException) as excinfo:
            get_fund("000001")

    assert excinfo.value.status_code == expected_status
    assert excinfo.value.detail == str(error)
