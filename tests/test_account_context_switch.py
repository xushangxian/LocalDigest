"""账号上下文：GUI 切号同步 + 采集收尾不覆盖外部切换。"""
import pytest

from localdigest import account_context, accounts
from localdigest.account_context import (
    get_account, restore_after_pipeline, set_account)
from localdigest.facade import LocalFacade


@pytest.fixture(autouse=True)
def _restore_account():
    prev = get_account()
    yield
    set_account(prev)


def test_facade_set_active_syncs_context(monkeypatch):
    """GUI 切号必须同步采集上下文，且用实际生效值而非入参。"""
    monkeypatch.setattr(accounts, "set_active", lambda platform, key: None)
    monkeypatch.setattr(accounts, "active_key",
                        lambda platform, refresh=True: "qq:actual")
    LocalFacade().set_active_account("qq", "qq:requested")
    assert get_account() == "qq:actual"


def test_facade_set_active_clears_when_key_rejected(monkeypatch):
    monkeypatch.setattr(accounts, "set_active", lambda platform, key: None)
    monkeypatch.setattr(accounts, "active_key", lambda platform, refresh=True: None)
    set_account("qq:old")
    LocalFacade().set_active_account("qq", "not-in-registry")
    assert get_account() == ""


def test_restore_after_pipeline_normal():
    set_account("qq:pipeline")
    restore_after_pipeline("qq:old", "qq:pipeline")
    assert get_account() == "qq:old"


def test_restore_after_pipeline_preserves_external_switch():
    """采集期间 GUI 切号后，收尾不得回退到旧账号。"""
    set_account("qq:pipeline")
    set_account("wechat:new")          # 模拟 facade.set_active_account 的外部同步
    restore_after_pipeline("qq:old", "qq:pipeline")
    assert get_account() == "wechat:new"


def test_safe_key_avoids_windows_illegal_path():
    safe = accounts._safe("qq:2858578071")
    assert safe == "qq_2858578071"
    assert ":" not in safe
