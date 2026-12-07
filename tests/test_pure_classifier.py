"""轻量分类器：纯标准库权重与 sklearn 概率一致，且不加载 numpy/scipy。"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from localdigest.ml import classifier as clf
from localdigest.ml import pure_model

ROOT = Path(__file__).resolve().parents[1]


class FakeJoblibModel:
    """必须定义在模块层，joblib/pickle 才能序列化。"""

    def predict_proba(self, texts):
        return [[0.2, 0.8] for _ in texts]


@pytest.fixture(autouse=True)
def _reset_model_cache():
    clf.reset_for_test()
    yield
    clf.reset_for_test()


def _real_pure_path() -> Path | None:
    p = ROOT / "models" / "notice_classifier.pure.json"
    return p if p.is_file() else None


def test_pure_weight_matches_sklearn_probability():
    pure_path = _real_pure_path()
    joblib_path = ROOT / "models" / "notice_classifier.joblib"
    if pure_path is None or not joblib_path.is_file():
        pytest.skip("仓库权重未生成（纯 JSON 或 joblib 缺失）")
    joblib = pytest.importorskip("joblib")

    sk = joblib.load(joblib_path)
    pure = pure_model.load(pure_path)
    for text in (
        "请各位同学明天上午10点到报告厅开会",
        "收到，谢谢老师",
        "哈哈哈哈",
        "截止日期12月1日，请将作业提交到学习通",
        "",
    ):
        a = float(sk.predict_proba([text])[0][1])
        b = float(pure.predict_proba([text])[0][1])
        assert b == pytest.approx(a, abs=1e-9), text


def test_real_weights_prefer_pure_source(monkeypatch):
    if _real_pure_path() is None:
        pytest.skip("仓库轻量权重未生成")
    monkeypatch.delenv("LOCALDIGEST_MODEL_DIR", raising=False)
    assert clf.is_available() is True
    assert clf.model_source() == "pure"
    assert clf.model_meta().get("thresholds", {}).get("drop_below") == 0.185


def test_pure_inference_does_not_import_numpy_or_sklearn():
    """子进程隔离验证：导入推理链路后 sys.modules 里不该出现重型库。"""
    code = """
import sys
from localdigest.ml import classifier
assert classifier.model_source() == 'pure'
heavy = {'numpy', 'scipy', 'sklearn', 'joblib'}
loaded = heavy & {m.split('.')[0] for m in sys.modules}
assert not loaded, f'不该加载 {loaded}'
"""
    proc = subprocess.run([sys.executable, "-c", code], cwd=ROOT,
                          capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr


def test_missing_pure_weight_falls_back_to_joblib(tmp_path, monkeypatch):
    """只有旧 joblib 权重时仍可用，行为与改造前一致。"""
    joblib = pytest.importorskip("joblib")

    d = tmp_path / "models"
    d.mkdir()
    joblib.dump(FakeJoblibModel(), d / "notice_classifier.joblib")
    monkeypatch.setenv("LOCALDIGEST_MODEL_DIR", str(d))
    assert clf.is_available() is True
    assert clf.model_source() == "sklearn"
