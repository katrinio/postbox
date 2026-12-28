from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from enum import StrEnum
from typing import TYPE_CHECKING, Any, Self

import pycountry
from sqlalchemy import (
    CheckConstraint,
    Date,
    Enum,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    case,
    func,
    or_,
    select,
)
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column, relationship, selectinload

from postbox.database.base import ActiveRecord

if TYPE_CHECKING:
    from postbox.models.correspondent import Correspondent
    from postbox.models.user import User


class MailDirection(StrEnum):
    OUTGOING = "outgoing"
    INCOMING = "incoming"


class MailNoteError(ValueError):
    """Raised when a mail note cannot be saved."""


class MailGeographyError(ValueError):
    """Raised when mail geography cannot be saved or queried."""


MAX_NOTE_LENGTH = 1000
MAX_CITY_LENGTH = 120


class MailJournalFilter(StrEnum):
    ALL = "all"
    OUTGOING = "outgoing"
    INCOMING = "incoming"


@dataclass(frozen=True, slots=True)
class MailJournalStats:
    total: int
    outgoing: int
    incoming: int


@dataclass(frozen=True, slots=True)
class MailGeography:
    origin_country_code: str | None = None
    origin_city: str | None = None
    destination_country_code: str | None = None
    destination_city: str | None = None


@dataclass(frozen=True, slots=True)
class MailJournalPage:
    items: list[MailItem]
    view: MailJournalFilter
    page: int
    pages: int
    total: int


class MailItem(ActiveRecord):
    """A paper letter or postcard travelling between a user and a correspondent."""

    __tablename__ = "mail_items"
    __table_args__ = (
        ForeignKeyConstraint(
            ["correspondent_id", "owner_id"],
            ["correspondents.id", "correspondents.owner_id"],
            name="fk_mail_items_correspondent_owner",
        ),
        CheckConstraint(
            "received_at IS NULL OR received_at >= sent_at",
            name="ck_mail_items_received_after_sent",
        ),
        CheckConstraint(
            "(direction = 'outgoing' AND sent_at IS NOT NULL) OR (direction = 'incoming' AND received_at IS NOT NULL)",
            name="ck_mail_items_direction_dates",
        ),
        Index("ix_mail_items_owner_direction_sent", "owner_id", "direction", "sent_at"),
    )

    owner_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    correspondent_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    direction: Mapped[MailDirection] = mapped_column(
        Enum(
            MailDirection,
            name="mail_direction",
            values_callable=lambda choices: [choice.value for choice in choices],
        ),
        nullable=False,
    )
    sent_at: Mapped[date | None] = mapped_column(Date)
    received_at: Mapped[date | None] = mapped_column(Date)
    note: Mapped[str | None] = mapped_column(Text)
    origin_country_code: Mapped[str | None] = mapped_column(String(2))
    origin_city: Mapped[str | None] = mapped_column(String(120))
    destination_country_code: Mapped[str | None] = mapped_column(String(2))
    destination_city: Mapped[str | None] = mapped_column(String(120))

    owner: Mapped[User] = relationship(
        back_populates="mail_items",
        overlaps="correspondent,mail_items",
    )
    correspondent: Mapped[Correspondent | None] = relationship(
        back_populates="mail_items",
        overlaps="owner,mail_items",
    )

    @property
    def journal_date(self) -> date:
        value = self.sent_at if self.direction is MailDirection.OUTGOING else self.received_at
        if value is None:
            message = f"{self.direction.value} mail {self.id} has no journal date"
            raise ValueError(message)
        return value

    @staticmethod
    def normalize_note(note: str) -> str:
        normalized = note.strip()
        if not normalized:
            raise MailNoteError("Заметка не может быть пустой.")
        if len(normalized) > MAX_NOTE_LENGTH:
            raise MailNoteError(f"Заметка слишком длинная (максимум {MAX_NOTE_LENGTH} символов).")
        return normalized

    @staticmethod
    def normalize_country_code(value: str | None) -> str | None:
        if value is None:
            return None
        normalized = value.strip()
        if not normalized:
            return None
        if len(normalized) != 2 or not normalized.isascii() or not normalized.isalpha():
            raise MailGeographyError("Выберите страну из списка.")
        code_upper = normalized.upper()
        if pycountry.countries.get(alpha_2=code_upper) is None:
            raise MailGeographyError(f"Неизвестная страна: {code_upper}. Выберите страну из списка.")
        return code_upper

    @staticmethod
    def normalize_city(value: str | None) -> str | None:
        if value is None:
            return None
        normalized = value.strip()
        if not normalized:
            return None
        if len(normalized) > MAX_CITY_LENGTH:
            raise MailGeographyError(f"Название города слишком длинное (максимум {MAX_CITY_LENGTH} символов).")
        return normalized

    @classmethod
    def normalize_geography(
        cls,
        *,
        origin_country_code: str | None = None,
        origin_city: str | None = None,
        destination_country_code: str | None = None,
        destination_city: str | None = None,
    ) -> MailGeography:
        return MailGeography(
            origin_country_code=cls.normalize_country_code(origin_country_code),
            origin_city=cls.normalize_city(origin_city),
            destination_country_code=cls.normalize_country_code(destination_country_code),
            destination_city=cls.normalize_city(destination_city),
        )

    async def set_note(self, session: AsyncSession, *, note: str | None) -> MailItem:
        self.note = None if note is None else self.normalize_note(note)
        return await self.save(session)

    async def set_geography(
        self,
        session: AsyncSession,
        *,
        origin_country_code: str | None = None,
        origin_city: str | None = None,
        destination_country_code: str | None = None,
        destination_city: str | None = None,
    ) -> MailItem:
        geography = self.normalize_geography(
            origin_country_code=origin_country_code,
            origin_city=origin_city,
            destination_country_code=destination_country_code,
            destination_city=destination_city,
        )
        self.origin_country_code = geography.origin_country_code
        self.origin_city = geography.origin_city
        self.destination_country_code = geography.destination_country_code
        self.destination_city = geography.destination_city
        return await self.save(session)

    @classmethod
    async def create(cls, session: AsyncSession, **values: Any) -> Self:
        geography = cls.normalize_geography(
            origin_country_code=values.pop("origin_country_code", None),
            origin_city=values.pop("origin_city", None),
            destination_country_code=values.pop("destination_country_code", None),
            destination_city=values.pop("destination_city", None),
        )
        record = cls(
            **values,
            origin_country_code=geography.origin_country_code,
            origin_city=geography.origin_city,
            destination_country_code=geography.destination_country_code,
            destination_city=geography.destination_city,
        )
        return await record.save(session)

    @classmethod
    async def journal_stats(cls, session: AsyncSession, owner_id: int) -> MailJournalStats:
        statement = select(
            func.count(cls.id),
            func.count(cls.id).filter(cls.direction == MailDirection.OUTGOING),
            func.count(cls.id).filter(cls.direction == MailDirection.INCOMING),
        ).where(cls.owner_id == owner_id)
        total, outgoing, incoming = (await session.execute(statement)).one()
        return MailJournalStats(
            total=int(total),
            outgoing=int(outgoing),
            incoming=int(incoming),
        )

    @classmethod
    async def correspondent_stats(cls, session: AsyncSession, owner_id: int, correspondent_id: int) -> tuple[int, int]:
        statement = select(
            func.count(cls.id).filter(cls.direction == MailDirection.OUTGOING),
            func.count(cls.id).filter(cls.direction == MailDirection.INCOMING),
        ).where(cls.owner_id == owner_id, cls.correspondent_id == correspondent_id)
        outgoing, incoming = (await session.execute(statement)).one()
        return int(outgoing), int(incoming)

    @classmethod
    async def journal_page(
        cls,
        session: AsyncSession,
        owner_id: int,
        *,
        view: MailJournalFilter,
        correspondent_id: int | None = None,
        country_code: str | None = None,
        page: int = 1,
        page_size: int | None = 5,
    ) -> MailJournalPage:
        conditions = [cls.owner_id == owner_id]
        if correspondent_id is not None:
            conditions.append(cls.correspondent_id == correspondent_id)
        if view is MailJournalFilter.OUTGOING:
            conditions.append(cls.direction == MailDirection.OUTGOING)
        elif view is MailJournalFilter.INCOMING:
            conditions.append(cls.direction == MailDirection.INCOMING)
        if country_code:
            conditions.append(
                or_(
                    cls.origin_country_code == country_code,
                    cls.destination_country_code == country_code,
                )
            )

        total = int(await session.scalar(select(func.count(cls.id)).where(*conditions)) or 0)
        # page_size=None returns every matching item on one page (the map).
        pages = 1 if page_size is None else max(1, (total + page_size - 1) // page_size)
        current_page = min(max(1, page), pages)
        journal_date = case(
            (cls.direction == MailDirection.OUTGOING, cls.sent_at),
            else_=cls.received_at,
        )
        statement = (
            select(cls)
            .options(selectinload(cls.correspondent))
            .where(*conditions)
            .order_by(journal_date.desc(), cls.id.desc())
            .offset(0 if page_size is None else (current_page - 1) * page_size)
            .limit(page_size)
        )
        items = list(await session.scalars(statement))
        return MailJournalPage(
            items=items,
            view=view,
            page=current_page,
            pages=pages,
            total=total,
        )

    @classmethod
    async def recent_places(
        cls, session: AsyncSession, owner_id: int
    ) -> tuple[dict[str, str] | None, dict[str, dict[str, str]]]:
        """Last known places for prefilling a new letter.

        Returns the owner's own side of the newest letter that has one (origin when sent,
        destination when received) and, per correspondent name, their side of the newest
        letter with them. A place is {"city": ..., "country": ...}, empty strings when unknown.
        """
        from postbox.models.correspondent import Correspondent

        journal_date = case((cls.direction == MailDirection.OUTGOING, cls.sent_at), else_=cls.received_at)
        rows = await session.execute(
            select(
                cls.direction,
                cls.origin_city,
                cls.origin_country_code,
                cls.destination_city,
                cls.destination_country_code,
                Correspondent.name,
            )
            .outerjoin(Correspondent, Correspondent.id == cls.correspondent_id)
            .where(cls.owner_id == owner_id)
            .order_by(journal_date.desc(), cls.id.desc())
        )
        mine: dict[str, str] | None = None
        theirs: dict[str, dict[str, str]] = {}
        for direction, origin_city, origin_country, destination_city, destination_country, name in rows:
            outgoing = direction is MailDirection.OUTGOING
            own = (origin_city, origin_country) if outgoing else (destination_city, destination_country)
            other = (destination_city, destination_country) if outgoing else (origin_city, origin_country)
            if mine is None and any(own):
                mine = {"city": own[0] or "", "country": own[1] or ""}
            if name is not None and any(other):
                theirs.setdefault(name, {"city": other[0] or "", "country": other[1] or ""})
        return mine, theirs

    @classmethod
    async def country_codes_for_owner(cls, session: AsyncSession, owner_id: int) -> list[str]:
        origin = select(cls.origin_country_code.label("country_code")).where(
            cls.owner_id == owner_id,
            cls.origin_country_code.is_not(None),
        )
        destination = select(cls.destination_country_code.label("country_code")).where(
            cls.owner_id == owner_id,
            cls.destination_country_code.is_not(None),
        )
        countries = origin.union(destination).subquery()
        statement = select(countries.c.country_code).order_by(countries.c.country_code)
        return list(await session.scalars(statement))

    @classmethod
    async def find_for_owner(
        cls,
        session: AsyncSession,
        *,
        owner_id: int,
        mail_id: int,
    ) -> MailItem | None:
        statement = (
            select(cls).options(selectinload(cls.correspondent)).where(cls.id == mail_id, cls.owner_id == owner_id)
        )
        return await session.scalar(statement)
