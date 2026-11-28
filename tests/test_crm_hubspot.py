import json

import httpx
import pytest
import respx

from voiceops.config import load_config
from voiceops.crm.base import CRMError
from voiceops.crm.hubspot import API, HubSpotCRM
from voiceops.models import CallStatus


def crm():
    return HubSpotCRM("tok", load_config().crm.field_map,
                      client=httpx.AsyncClient(base_url=API), backoff_s=0)


CONTACT = {"id": "101", "properties": {"firstname": "Ravi", "lastname": "Kumar",
                                       "phone": "+91 98450 12345", "project_type": "villa",
                                       "ai_call_attempts": "2", "call_consent": "false"}}


@respx.mock
async def test_list_new_leads_filters_and_maps():
    route = respx.post(f"{API}/crm/v3/objects/contacts/search").mock(
        return_value=httpx.Response(200, json={"results": [CONTACT]}))
    (lead,) = await crm().list_new_leads()
    body = json.loads(route.calls[0].request.content)
    ops = [g["filters"][0]["operator"] for g in body["filterGroups"]]
    assert ops == ["NOT_HAS_PROPERTY", "EQ"]
    assert route.calls[0].request.headers["Authorization"] == "Bearer tok"
    assert lead.ref == "hubspot:101" and lead.name == "Ravi Kumar"
    assert lead.project_type == "villa" and lead.attempts == 2 and lead.consent is False


@respx.mock
async def test_update_maps_fields_and_enums():
    route = respx.patch(f"{API}/crm/v3/objects/contacts/101").mock(
        return_value=httpx.Response(200, json={}))
    await crm().update_lead("101", {"ai_call_status": CallStatus.INTERESTED, "summary": "s",
                                    "location": "Whitefield", "plot_size": "30x40"})
    props = json.loads(route.calls[0].request.content)["properties"]
    assert props == {"ai_call_status": "INTERESTED", "ai_call_summary": "s",
                     "site_location": "Whitefield"}


@respx.mock
async def test_add_note_associates_contact():
    route = respx.post(f"{API}/crm/v3/objects/notes").mock(return_value=httpx.Response(201, json={}))
    await crm().add_note("101", "line1\nline2")
    body = json.loads(route.calls[0].request.content)
    assert body["properties"]["hs_note_body"] == "line1<br>line2"
    assert body["associations"][0]["to"]["id"] == "101"
    assert body["associations"][0]["types"][0]["associationTypeId"] == 202


@respx.mock
async def test_retries_429_then_raises():
    route = respx.get(f"{API}/crm/v3/objects/contacts/101").mock(
        return_value=httpx.Response(429, headers={"Retry-After": "0"}))
    with pytest.raises(CRMError):
        await crm().get_lead("101")
    assert route.call_count == 4


@respx.mock
async def test_retry_then_success():
    respx.get(f"{API}/crm/v3/objects/contacts/101").mock(side_effect=[
        httpx.Response(429, headers={"Retry-After": "0"}), httpx.Response(200, json=CONTACT)])
    assert (await crm().get_lead("101")).name == "Ravi Kumar"


@respx.mock
async def test_ensure_schema_creates_missing_only():
    respx.get(f"{API}/crm/v3/properties/contacts/groups/ai_calling").mock(
        return_value=httpx.Response(200, json={}))
    respx.get(url__regex=rf"{API}/crm/v3/properties/contacts/(?!groups).*").mock(
        side_effect=lambda req: httpx.Response(200 if req.url.path.endswith("project_type") else 404))
    created = respx.post(f"{API}/crm/v3/properties/contacts").mock(
        return_value=httpx.Response(201, json={}))
    names = await crm().ensure_schema()
    assert "project_type" not in names and "ai_call_status" in names and len(names) == 8
    status_body = next(json.loads(c.request.content) for c in created.calls
                       if json.loads(c.request.content)["name"] == "ai_call_status")
    assert {"NEW", "DO_NOT_CALL"} <= {o["value"] for o in status_body["options"]}
