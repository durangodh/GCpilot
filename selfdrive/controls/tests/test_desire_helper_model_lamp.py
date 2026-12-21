"""The model lamp setting is read inside modeld (DesireHelper): reading it must not fail, and it is on only while the
K-model Nav drives."""
import pytest

from openpilot.common.params import Params
from openpilot.selfdrive.controls.lib.desire_helper import DesireHelper

KEYS = ("AutoBlinkerControl", "ModelDesireIndicator", "DrivingModelActive", "CanfdBlinkerControl", "CanfdBlinkerKick")


@pytest.fixture
def params():
  p = Params()
  saved = {k: p.get(k) for k in KEYS}
  yield p
  for k, v in saved.items():
    if v is None:
      p.remove(k)
    else:
      p.put(k, v)


@pytest.mark.parametrize("model, expected", [("default", False), ("kmodel_nav", True)])
def test_model_lamp_only_with_kmodel_nav(params, model, expected):
  params.put("AutoBlinkerControl", 1)
  params.put_bool("ModelDesireIndicator", True)
  params.put_bool("CanfdBlinkerControl", False)
  params.put_bool("CanfdBlinkerKick", False)
  params.put("DrivingModelActive", model)
  dh = DesireHelper(fingerprint="HYUNDAI_GENESIS", boundary_indicator_supported=True)
  dh.frame = 1
  dh._update_params_periodic()
  assert dh.model_desire_indicator_enabled is expected
