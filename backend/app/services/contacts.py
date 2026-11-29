"""Contacts: one per phone number per business."""

import uuid

from sqlalchemy import func
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Contact


async def upsert_contact(
    session: AsyncSession,
    tenant_id: uuid.UUID,
    *,
    name: str | None,
    phone_e164: str | None,
    postcode: str | None,
    email: str | None = None,
) -> uuid.UUID:
    """Find or create the contact for a phone number. New details fill gaps and update
    what changed; empty values never erase what we already know."""
    if phone_e164 is None:
        contact = Contact(tenant_id=tenant_id, name=name, postcode=postcode, email=email)
        session.add(contact)
        await session.flush()
        return contact.id
    values = insert(Contact).values(
        id=uuid.uuid7(),
        tenant_id=tenant_id,
        name=name,
        phone_e164=phone_e164,
        postcode=postcode,
        email=email,
    )
    stmt = values.on_conflict_do_update(
        index_elements=[Contact.tenant_id, Contact.phone_e164],
        index_where=Contact.phone_e164.is_not(None),
        set_={
            "name": func.coalesce(values.excluded.name, Contact.name),
            "postcode": func.coalesce(values.excluded.postcode, Contact.postcode),
            "email": func.coalesce(values.excluded.email, Contact.email),
            "updated_at": func.now(),
        },
    ).returning(Contact.id)
    contact_id: uuid.UUID = (await session.execute(stmt)).scalar_one()
    return contact_id
