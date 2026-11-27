from voiceops.config import load_config
from voiceops.crm import make_crm
from voiceops.crm.mock import MockCRM
from voiceops.models import CallStatus
from voiceops.store import Store


def make() -> MockCRM:
    s = Store("sqlite://")
    s.init()
    cfg = load_config()
    cfg.crm.adapter = "mock"
    crm = make_crm(cfg, s)
    assert isinstance(crm, MockCRM)
    return crm


async def test_mock_contract():
    crm = make()
    lead = crm.add_lead(name="Ravi Kumar", phone="9845012345", project_type="villa")
    assert lead.ref == f"mock:{lead.id}"
    new = await crm.list_new_leads()
    assert [l.id for l in new] == [lead.id]

    await crm.update_lead(lead.id, {"ai_call_status": CallStatus.CALL_QUEUED, "attempts": 1})
    assert await crm.list_new_leads() == []
    got = await crm.get_lead(lead.id)
    assert got.ai_call_status == CallStatus.CALL_QUEUED and got.attempts == 1

    await crm.add_note(lead.id, "Called; interested")
    assert crm.notes(lead.id) == ["Called; interested"]
    assert await crm.ensure_schema() == []


async def test_unknown_lead_raises():
    crm = make()
    import pytest
    from voiceops.crm.base import CRMError
    with pytest.raises(CRMError):
        await crm.get_lead("nope")
