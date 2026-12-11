from __future__ import annotations

import io
import json
import re
import time
from dataclasses import dataclass
from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands

try:
    from main import (
        OWNER_ID,
        XM_ERROR,
        XM_NEUTRAL,
        XM_PRIMARY,
        XM_SUCCESS,
        XM_WARNING,
        is_module_locked,
        make_embed,
    )
except ImportError:
    OWNER_ID = 1192929013669298319
    XM_PRIMARY = discord.Color.from_rgb(200, 25, 35)
    XM_SUCCESS = discord.Color.from_rgb(34, 139, 87)
    XM_WARNING = discord.Color.from_rgb(218, 165, 32)
    XM_ERROR = discord.Color.from_rgb(136, 18, 24)
    XM_NEUTRAL = discord.Color.from_rgb(43, 45, 49)

    def make_embed(
        title: str,
        description: str,
        color: discord.Color = XM_PRIMARY,
        fields: list[tuple[str, str, bool]] | None = None,
    ) -> discord.Embed:
        embed = discord.Embed(
            title=title,
            description=description,
            color=color,
            timestamp=discord.utils.utcnow(),
        )
        if fields:
            for name, value, inline in fields:
                embed.add_field(name=name, value=value, inline=inline)
        embed.set_footer(text="X Management • Administrative Control System")
        return embed

    async def is_module_locked(bot: commands.Bot, mod_name: str) -> bool:
        return False


STORAGE_CHANNEL_ID = 1579720350915235901
META_PREFIX = "<!--XM_NOTE_META:"
META_SUFFIX = "-->"

# Custom X Management Emoji Set
E_LOGS = "<:Logs:1580711812670816377>"
E_CHECK = "<:Check:1580711789367136316>"
E_INFO = "<:Information:1580711347300081856>"
E_OWNER = "<:Owner:1580711269105672293>"
E_BOOK = "<:Book:1580711250889805835>"
E_WARNING = "<:Warning:1580711137509380117>"
E_HOME = "<:Home:1580711118916161636>"
E_MEMBER = "<:Member:1580711100457164830>"
E_DATABASE = "<:Database:1580949798410789020>"
E_YES = "<:Yes:1580714782728913006>"
E_MAYBE = "<:Maybe:1580714749467951259>"
E_NO = "<:No:1580714703813091463>"
E_INACTIVE = "<:Inactive:1580950146102075522>"
E_STATS = "<:Statistics:1580950093107044412>"
E_ACTIVE = "<:Active:1580950022881677352>"
E_SETTINGS = "<:Settings:1580949920733601842>"


def _sanitize_filename(raw: str | None, fallback_title: str, default_ext: str = ".txt") -> str:
    source = (raw or "").strip() or fallback_title.strip() or "note"
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", source).strip("._")
    if not cleaned:
        cleaned = "note"
    if not re.search(r"\.[A-Za-z0-9]{1,8}$", cleaned):
        cleaned += default_ext
    return cleaned[:100]


def _parse_case_number(raw: str | None) -> int | None:
    if not raw:
        return None
    m = re.search(r"(?:case\s*#?|#)?\s*(\d+)", raw.strip(), re.IGNORECASE)
    if not m:
        return None
    val = int(m.group(1))
    return val if val >= 1 else None


@dataclass
class NoteEntry:
    case_number: int
    name: str
    filename: str
    content: str
    author_id: int
    author_name: str
    created_at: int
    updated_at: int
    image_url: Optional[str] = None
    image_filename: Optional[str] = None
    message: Optional[discord.Message] = None

    @property
    def case_label(self) -> str:
        return f"Case #{self.case_number}"

    def to_meta_dict(self) -> dict:
        return {
            "case_number": self.case_number,
            "name": self.name,
            "filename": self.filename,
            "author_id": self.author_id,
            "author_name": self.author_name,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "image_filename": self.image_filename,
        }

    def serialize_meta_line(self) -> str:
        encoded = json.dumps(self.to_meta_dict(), separators=(",", ":"), ensure_ascii=False)
        return f"{META_PREFIX}{encoded}{META_SUFFIX}"

    def matches_query(self, query: str) -> bool:
        q = query.strip().lower()
        if not q:
            return True
        parsed_num = _parse_case_number(q)
        if parsed_num is not None and self.case_number == parsed_num:
            return True
        return (
            q == str(self.case_number)
            or q == f"case {self.case_number}"
            or q == f"case #{self.case_number}"
            or q in self.name.lower()
            or q in self.filename.lower()
            or q in self.content.lower()
        )

    def build_storage_embed(self) -> discord.Embed:
        body = self.content.strip() if self.content.strip() else f"{E_INFO} *[No note body recorded]*"
        embed = make_embed(
            f"{E_DATABASE} {self.case_label} — {self.name}",
            body[:3900],
            XM_PRIMARY,
            fields=[
                (f"{E_LOGS} Case ID", f"`Case {self.case_number}`", True),
                (f"{E_BOOK} Name", f"`{self.name}`", True),
                (f"{E_SETTINGS} Filename", f"`{self.filename}`", True),
                (f"{E_MEMBER} Author", f"{self.author_name} (`{self.author_id}`)", True),
                (f"{E_ACTIVE} Created", f"<t:{self.created_at}:R>", True),
                (f"{E_STATS} Updated", f"<t:{self.updated_at}:R>", True),
            ],
        )
        if self.image_url:
            embed.set_image(url=self.image_url)
        return embed

    def build_view_embed(self) -> discord.Embed:
        body = self.content.strip() if self.content.strip() else f"{E_INFO} *[No note body recorded]*"
        embed = make_embed(
            f"{E_BOOK} {self.case_label} — {self.name}",
            body[:3950],
            XM_NEUTRAL,
            fields=[
                (f"{E_LOGS} Case ID", f"`Case {self.case_number}`", True),
                (f"{E_BOOK} Name", f"`{self.name}`", True),
                (f"{E_SETTINGS} Filename", f"`{self.filename}`", True),
                (f"{E_STATS} Updated", f"<t:{self.updated_at}:f>", True),
                (f"{E_DATABASE} Registry", f"<#{STORAGE_CHANNEL_ID}>", True),
            ],
        )
        if self.image_url:
            embed.set_image(url=self.image_url)
        return embed


class NoteSelectMenu(discord.ui.Select):
    def __init__(self, browser: "NoteBrowserView", page_notes: list[NoteEntry]):
        self.browser = browser
        options: list[discord.SelectOption] = []
        for entry in page_notes[:10]:
            label = f"Case #{entry.case_number} | {entry.name}"[:100]
            desc = f"File: {entry.filename}"[:100]
            emoji = (
                discord.PartialEmoji.from_str(E_STATS)
                if entry.image_url
                else discord.PartialEmoji.from_str(E_BOOK)
            )
            options.append(
                discord.SelectOption(
                    label=label,
                    description=desc,
                    value=str(entry.case_number),
                    emoji=emoji,
                )
            )
        super().__init__(
            placeholder=f"Select a case note to inspect...",
            min_values=1,
            max_values=1,
            options=options,
        )

    async def callback(self, interaction: discord.Interaction):
        try:
            case_num = int(self.values[0])
        except ValueError:
            await interaction.response.send_message(
                f"{E_WARNING} Invalid note selection.", ephemeral=True
            )
            return

        entry = self.browser.cog.notes_cache.get(case_num)
        if entry is None:
            entries = await self.browser.cog._load_all_notes()
            entry = next((e for e in entries if e.case_number == case_num), None)

        if entry is None:
            await interaction.response.send_message(
                f"{E_NO} Case `#{case_num}` no longer exists in storage.", ephemeral=True
            )
            return

        detail_view = NoteDetailView(
            cog=self.browser.cog,
            entries=self.browser.entries,
            return_page=self.browser.page,
            title_prefix=self.browser.title_prefix,
        )
        await interaction.response.edit_message(embed=entry.build_view_embed(), view=detail_view)


class NoteDetailView(discord.ui.View):
    def __init__(
        self,
        cog: "Note",
        entries: list[NoteEntry],
        return_page: int,
        title_prefix: str,
    ):
        super().__init__(timeout=180)
        self.cog = cog
        self.entries = entries
        self.return_page = return_page
        self.title_prefix = title_prefix

    @discord.ui.button(
        label="Back to Menu",
        emoji=discord.PartialEmoji.from_str(E_HOME),
        style=discord.ButtonStyle.secondary,
    )
    async def back_to_menu(self, interaction: discord.Interaction, button: discord.ui.Button):
        browser = NoteBrowserView(
            cog=self.cog,
            entries=self.entries,
            page=self.return_page,
            title_prefix=self.title_prefix,
        )
        await interaction.response.edit_message(embed=browser.build_menu_embed(), view=browser)


class NoteBrowserView(discord.ui.View):
    PER_PAGE = 10

    def __init__(
        self,
        cog: "Note",
        entries: list[NoteEntry],
        page: int = 0,
        title_prefix: str = "Case Notes Registry",
    ):
        super().__init__(timeout=180)
        self.cog = cog
        self.entries = entries
        self.title_prefix = title_prefix
        self.total_pages = max(1, (len(entries) + self.PER_PAGE - 1) // self.PER_PAGE)
        self.page = max(0, min(page, self.total_pages - 1))
        self._build_components()

    def _slice_page(self) -> list[NoteEntry]:
        start = self.page * self.PER_PAGE
        return self.entries[start : start + self.PER_PAGE]

    def _build_components(self):
        self.clear_items()
        page_notes = self._slice_page()
        if page_notes:
            self.add_item(NoteSelectMenu(self, page_notes))

        prev_btn = discord.ui.Button(
            label="Prev",
            emoji=discord.PartialEmoji.from_str(E_INACTIVE),
            style=discord.ButtonStyle.primary,
            disabled=self.page <= 0,
            row=1,
        )
        prev_btn.callback = self.on_prev

        page_btn = discord.ui.Button(
            label=f"Page {self.page + 1}/{self.total_pages}",
            emoji=discord.PartialEmoji.from_str(E_LOGS),
            style=discord.ButtonStyle.secondary,
            disabled=True,
            row=1,
        )

        next_btn = discord.ui.Button(
            label="Next",
            emoji=discord.PartialEmoji.from_str(E_ACTIVE),
            style=discord.ButtonStyle.primary,
            disabled=self.page >= self.total_pages - 1,
            row=1,
        )
        next_btn.callback = self.on_next

        self.add_item(prev_btn)
        self.add_item(page_btn)
        self.add_item(next_btn)

    def build_menu_embed(self) -> discord.Embed:
        page_notes = self._slice_page()
        if not page_notes:
            desc = f"{E_INFO} No matching notes found in the registry."
        else:
            lines: list[str] = []
            start_idx = self.page * self.PER_PAGE
            for offset, item in enumerate(page_notes, start=start_idx + 1):
                img_badge = f" {E_STATS}" if item.image_url else ""
                lines.append(
                    f"{E_BOOK} **`{offset}.`** `Case #{item.case_number}` — **{item.name}** (`{item.filename}`){img_badge}\n"
                    f"└ {E_MEMBER} *Updated <t:{item.updated_at}:R> by {item.author_name}*"
                )
            desc = "\n".join(lines)[:3950]

        embed = make_embed(
            f"{E_DATABASE} {self.title_prefix} ({len(self.entries)})",
            desc,
            XM_PRIMARY,
            fields=[
                (f"{E_LOGS} Pagination", f"Page `{self.page + 1}` of `{self.total_pages}` (10 per page)", True),
                (f"{E_DATABASE} Registry", f"<#{STORAGE_CHANNEL_ID}>", True),
            ],
        )
        return embed

    async def on_prev(self, interaction: discord.Interaction):
        self.page = max(0, self.page - 1)
        self._build_components()
        await interaction.response.edit_message(embed=self.build_menu_embed(), view=self)

    async def on_next(self, interaction: discord.Interaction):
        self.page = min(self.total_pages - 1, self.page + 1)
        self._build_components()
        await interaction.response.edit_message(embed=self.build_menu_embed(), view=self)


class Note(commands.Cog):
    """X Management case note registry backed by Discord channel history."""

    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.notes_cache: dict[int, NoteEntry] = {}

    def _is_owner(self, user: discord.abc.User | None) -> bool:
        return user is not None and user.id == OWNER_ID

    async def _get_storage_channel(self) -> discord.TextChannel | None:
        channel = self.bot.get_channel(STORAGE_CHANNEL_ID)
        if channel is None:
            try:
                channel = await self.bot.fetch_channel(STORAGE_CHANNEL_ID)
            except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                return None
        return channel if isinstance(channel, discord.TextChannel) else None

    def _parse_message_to_entry(self, msg: discord.Message) -> Optional[NoteEntry]:
        bot_id = self.bot.user.id if self.bot.user else None
        if bot_id is not None and msg.author.id != bot_id:
            return None

        raw = msg.content or ""
        meta: dict = {}
        meta_match = re.search(
            rf"{re.escape(META_PREFIX)}(\{{.*?\}}){re.escape(META_SUFFIX)}",
            raw,
            re.DOTALL,
        )
        if meta_match:
            try:
                meta = json.loads(meta_match.group(1))
            except Exception:
                meta = {}

        case_num: Optional[int] = None
        if isinstance(meta.get("case_number"), int) and meta["case_number"] >= 1:
            case_num = meta["case_number"]
        else:
            for line in raw.splitlines():
                parsed = _parse_case_number(line)
                if parsed is not None and line.strip().lower().startswith(("case ", "#")):
                    case_num = parsed
                    break
            if case_num is None and msg.embeds:
                title = msg.embeds[0].title or ""
                case_num = _parse_case_number(title)

        if case_num is None:
            return None

        body = ""
        if msg.embeds and msg.embeds[0].description:
            desc = msg.embeds[0].description
            if desc != f"{E_INFO} *[No note body recorded]*" and desc != "*[No note body recorded]*":
                body = desc
        else:
            lines = [
                ln
                for ln in raw.splitlines()
                if not ln.strip().startswith(META_PREFIX)
                and not ln.strip().lower().startswith(f"case {case_num}")
            ]
            body = "\n".join(lines).strip()

        image_url: Optional[str] = None
        image_filename: Optional[str] = meta.get("image_filename")
        if msg.attachments:
            att = msg.attachments[0]
            image_url = att.url
            image_filename = image_filename or att.filename
        elif msg.embeds and msg.embeds[0].image and msg.embeds[0].image.url:
            image_url = msg.embeds[0].image.url

        created_ts = int(meta.get("created_at") or msg.created_at.timestamp())
        updated_ts = int(
            meta.get("updated_at")
            or (msg.edited_at.timestamp() if msg.edited_at else msg.created_at.timestamp())
        )
        name = str(meta.get("name") or f"Case {case_num} Note").strip()
        filename = _sanitize_filename(meta.get("filename"), name, default_ext=".txt")
        author_id = int(meta.get("author_id") or msg.author.id)
        author_name = str(meta.get("author_name") or msg.author.display_name)

        return NoteEntry(
            case_number=case_num,
            name=name,
            filename=filename,
            content=body,
            author_id=author_id,
            author_name=author_name,
            created_at=created_ts,
            updated_at=updated_ts,
            image_url=image_url,
            image_filename=image_filename,
            message=msg,
        )

    async def _load_all_notes(self, channel: discord.TextChannel | None = None) -> list[NoteEntry]:
        target_channel = channel or await self._get_storage_channel()
        if target_channel is None:
            return sorted(self.notes_cache.values(), key=lambda e: e.case_number)

        found: dict[int, NoteEntry] = {}
        async for msg in target_channel.history(limit=None, oldest_first=True):
            entry = self._parse_message_to_entry(msg)
            if entry is not None:
                found[entry.case_number] = entry

        self.notes_cache = found
        return sorted(found.values(), key=lambda e: e.case_number)

    async def _find_case_entry(
        self, channel: discord.TextChannel, case_number: int
    ) -> Optional[NoteEntry]:
        entries = await self._load_all_notes(channel)
        for item in entries:
            if item.case_number == case_number:
                return item
        return None

    async def _prepare_discord_file(
        self,
        image: discord.Attachment | None,
        fallback_entry: NoteEntry | None = None,
    ) -> tuple[discord.File | None, str | None]:
        if image is not None:
            data = await image.read()
            safe_name = _sanitize_filename(
                image.filename,
                fallback_entry.name if fallback_entry else "attachment",
                default_ext=".png",
            )
            return discord.File(io.BytesIO(data), filename=safe_name), safe_name

        # Preserve existing stored image across edits if no new image was uploaded
        if fallback_entry and fallback_entry.image_url and fallback_entry.message:
            for att in fallback_entry.message.attachments:
                if att.url == fallback_entry.image_url or (
                    fallback_entry.image_filename and att.filename == fallback_entry.image_filename
                ):
                    try:
                        data = await att.read()
                        safe_name = _sanitize_filename(
                            fallback_entry.image_filename or att.filename,
                            fallback_entry.name,
                            default_ext=".png",
                        )
                        return discord.File(io.BytesIO(data), filename=safe_name), safe_name
                    except Exception:
                        break

        return None, fallback_entry.image_filename if fallback_entry else None

    async def _check_permissions(self, actor: discord.abc.User, act: str) -> discord.Embed | None:
        if act in {"create", "edit", "delete"} and not self._is_owner(actor):
            return make_embed(
                f"{E_NO} Access Denied",
                f"{E_OWNER} Only `{OWNER_ID}` can create, edit, or delete **X Management** case notes.",
                XM_ERROR,
            )
        if actor.id != OWNER_ID and await is_module_locked(self.bot, "note"):
            return make_embed(
                f"{E_INACTIVE} Module Locked",
                f"{E_WARNING} The **`Note`** module is currently locked by **X Management**.",
                XM_WARNING,
            )
        return None

    async def _handle_create(
        self,
        *,
        channel: discord.TextChannel,
        actor: discord.abc.User,
        case_number: int,
        name: str | None,
        filename: str | None,
        content: str | None,
        image: discord.Attachment | None,
    ) -> tuple[discord.Embed, NoteBrowserView | None]:
        existing = await self._find_case_entry(channel, case_number)
        if existing is not None:
            return (
                make_embed(
                    f"{E_WARNING} Case Already Exists",
                    f"{E_INFO} **Case #{case_number}** is already recorded. Use `edit` to update its contents.",
                    XM_WARNING,
                ),
                None,
            )

        cleaned_body = (content or "").strip()
        if not cleaned_body and image is None:
            return (
                make_embed(
                    f"{E_WARNING} Missing Content",
                    f"{E_INFO} Provide note content or attach an image when creating a case record.",
                    XM_WARNING,
                ),
                None,
            )

        note_name = (name or f"Case {case_number}").strip()[:120]
        note_filename = _sanitize_filename(filename, note_name, default_ext=".txt")
        now = int(time.time())
        author_name = getattr(actor, "global_name", None) or actor.display_name

        entry = NoteEntry(
            case_number=case_number,
            name=note_name,
            filename=note_filename,
            content=cleaned_body,
            author_id=actor.id,
            author_name=author_name,
            created_at=now,
            updated_at=now,
            image_filename=image.filename if image else None,
        )

        file_obj, saved_img_name = await self._prepare_discord_file(image)
        if saved_img_name:
            entry.image_filename = saved_img_name
            entry.image_url = f"attachment://{saved_img_name}"

        meta_line = entry.serialize_meta_line()
        if len(meta_line) > 2000:
            return (
                make_embed(
                    f"{E_NO} Metadata Too Long",
                    f"{E_WARNING} Note metadata exceeds Discord's 2,000-character message limit.",
                    XM_ERROR,
                ),
                None,
            )

        sent_msg = await channel.send(
            content=meta_line,
            embed=entry.build_storage_embed(),
            file=file_obj,
        )

        # Refresh entry from sent message so CDN attachment URL is populated
        refreshed = self._parse_message_to_entry(sent_msg) or entry
        if refreshed.image_url is None and sent_msg.attachments:
            refreshed.image_url = sent_msg.attachments[0].url
            refreshed.message = sent_msg
        self.notes_cache[case_number] = refreshed

        return (
            make_embed(
                f"{E_YES} Case Record Created",
                cleaned_body[:3800] if cleaned_body else f"{E_STATS} *[Image attached]*",
                XM_SUCCESS,
                fields=[
                    (f"{E_LOGS} Case ID", f"`Case {case_number}`", True),
                    (f"{E_BOOK} Name", f"`{refreshed.name}`", True),
                    (f"{E_SETTINGS} Filename", f"`{refreshed.filename}`", True),
                    (f"{E_DATABASE} Storage", f"<#{STORAGE_CHANNEL_ID}>", True),
                ],
            ),
            None,
        )

    async def _handle_edit(
        self,
        *,
        channel: discord.TextChannel,
        actor: discord.abc.User,
        case_number: int,
        name: str | None,
        filename: str | None,
        content: str | None,
        image: discord.Attachment | None,
    ) -> tuple[discord.Embed, NoteBrowserView | None]:
        existing = await self._find_case_entry(channel, case_number)
        if existing is None or existing.message is None:
            return (
                make_embed(
                    f"{E_NO} Case Not Found",
                    f"{E_INFO} **Case #{case_number}** was not found in the registry.",
                    XM_ERROR,
                ),
                None,
            )

        new_name = name.strip()[:120] if name and name.strip() else existing.name
        new_filename = (
            _sanitize_filename(filename, new_name, default_ext=".txt")
            if filename and filename.strip()
            else existing.filename
        )
        new_body = content.strip() if content is not None and content.strip() else existing.content
        if not new_body and image is None and not existing.image_url:
            return (
                make_embed(
                    f"{E_WARNING} Missing Content",
                    f"{E_INFO} Provide updated note content or attach an image to edit this case record.",
                    XM_WARNING,
                ),
                None,
            )

        now = int(time.time())
        author_name = getattr(actor, "global_name", None) or actor.display_name

        updated_entry = NoteEntry(
            case_number=case_number,
            name=new_name,
            filename=new_filename,
            content=new_body,
            author_id=existing.author_id,
            author_name=existing.author_name or author_name,
            created_at=existing.created_at,
            updated_at=now,
            image_url=existing.image_url,
            image_filename=existing.image_filename,
            message=existing.message,
        )

        file_obj, saved_img_name = await self._prepare_discord_file(image, fallback_entry=existing)
        if saved_img_name:
            updated_entry.image_filename = saved_img_name
            updated_entry.image_url = f"attachment://{saved_img_name}"

        meta_line = updated_entry.serialize_meta_line()
        if len(meta_line) > 2000:
            return (
                make_embed(
                    f"{E_NO} Metadata Too Long",
                    f"{E_WARNING} Note metadata exceeds Discord's 2,000-character message limit.",
                    XM_ERROR,
                ),
                None,
            )

        # Discord requires replacing message if re-attaching a file; edit in place when no file payload is needed
        if file_obj is not None:
            old_msg = existing.message
            sent_msg = await channel.send(
                content=meta_line,
                embed=updated_entry.build_storage_embed(),
                file=file_obj,
            )
            try:
                await old_msg.delete()
            except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                pass
            target_msg = sent_msg
        else:
            await existing.message.edit(
                content=meta_line,
                embed=updated_entry.build_storage_embed(),
            )
            target_msg = existing.message

        refreshed = self._parse_message_to_entry(target_msg) or updated_entry
        if refreshed.image_url is None and target_msg.attachments:
            refreshed.image_url = target_msg.attachments[0].url
            refreshed.message = target_msg
        self.notes_cache[case_number] = refreshed

        return (
            make_embed(
                f"{E_CHECK} Case Record Updated",
                new_body[:3800] if new_body else f"{E_STATS} *[Image attached]*",
                XM_SUCCESS,
                fields=[
                    (f"{E_LOGS} Case ID", f"`Case {case_number}`", True),
                    (f"{E_BOOK} Name", f"`{refreshed.name}`", True),
                    (f"{E_SETTINGS} Filename", f"`{refreshed.filename}`", True),
                    (f"{E_DATABASE} Storage", f"<#{STORAGE_CHANNEL_ID}>", True),
                ],
            ),
            None,
        )

    async def _handle_delete(
        self,
        *,
        channel: discord.TextChannel,
        case_number: int,
    ) -> tuple[discord.Embed, NoteBrowserView | None]:
        existing = await self._find_case_entry(channel, case_number)
        if existing is None or existing.message is None:
            return (
                make_embed(
                    f"{E_NO} Case Not Found",
                    f"{E_INFO} **Case #{case_number}** was not found in the registry.",
                    XM_ERROR,
                ),
                None,
            )

        await existing.message.delete()
        self.notes_cache.pop(case_number, None)
        return (
            make_embed(
                f"{E_WARNING} Case Record Deleted",
                f"{E_NO} Removed **Case #{case_number}** (`{existing.name}` / `{existing.filename}`) from <#{STORAGE_CHANNEL_ID}>.",
                XM_WARNING,
            ),
            None,
        )

    async def _handle_view(
        self,
        *,
        channel: discord.TextChannel,
        case_number: int | None,
        query: str | None,
    ) -> tuple[discord.Embed, NoteBrowserView | None]:
        entries = await self._load_all_notes(channel)

        if case_number is not None:
            match = next((e for e in entries if e.case_number == case_number), None)
            if match is None:
                return (
                    make_embed(
                        f"{E_NO} Case Not Found",
                        f"{E_INFO} **Case #{case_number}** was not found in the registry.",
                        XM_ERROR,
                    ),
                    None,
                )
            return match.build_view_embed(), None

        cleaned_q = (query or "").strip()
        if cleaned_q:
            # Exact name or filename match first
            exact = next(
                (
                    e
                    for e in entries
                    if e.name.lower() == cleaned_q.lower()
                    or e.filename.lower() == cleaned_q.lower()
                ),
                None,
            )
            if exact is not None:
                return exact.build_view_embed(), None

            matches = [e for e in entries if e.matches_query(cleaned_q)]
            if len(matches) == 1:
                return matches[0].build_view_embed(), None
            browser = NoteBrowserView(
                self,
                matches,
                page=0,
                title_prefix=f"Matches for '{cleaned_q}'",
            )
            return browser.build_menu_embed(), browser

        browser = NoteBrowserView(self, entries, page=0, title_prefix="Case Notes Registry")
        return browser.build_menu_embed(), browser

    async def _handle_search(
        self,
        *,
        channel: discord.TextChannel,
        query: str | None,
    ) -> tuple[discord.Embed, NoteBrowserView | None]:
        entries = await self._load_all_notes(channel)
        cleaned_q = (query or "").strip()
        matches = [e for e in entries if e.matches_query(cleaned_q)] if cleaned_q else entries
        title = f"Search: '{cleaned_q}'" if cleaned_q else "All Case Notes"
        browser = NoteBrowserView(self, matches, page=0, title_prefix=title)
        return browser.build_menu_embed(), browser

    async def _execute_note_action(
        self,
        *,
        actor: discord.abc.User,
        action: str,
        case_number: int | None = None,
        name: str | None = None,
        filename: str | None = None,
        content: str | None = None,
        query: str | None = None,
        image: discord.Attachment | None = None,
    ) -> tuple[discord.Embed, NoteBrowserView | None]:
        act = action.strip().lower()
        if act not in {"menu", "list", "view", "search", "create", "edit", "delete"}:
            return (
                make_embed(
                    f"{E_WARNING} Invalid Action",
                    f"{E_INFO} Unsupported action. Use `view`, `search`, `create`, `edit`, `delete`, or run `/note` alone for the menu.",
                    XM_WARNING,
                ),
                None,
            )

        perm_err = await self._check_permissions(actor, act)
        if perm_err is not None:
            return perm_err, None

        channel = await self._get_storage_channel()
        if channel is None:
            return (
                make_embed(
                    f"{E_NO} Storage Inaccessible",
                    f"{E_WARNING} Unable to access case storage channel (`{STORAGE_CHANNEL_ID}`).",
                    XM_ERROR,
                ),
                None,
            )

        if act in {"menu", "list"}:
            entries = await self._load_all_notes(channel)
            browser = NoteBrowserView(self, entries, page=0, title_prefix="Case Notes Registry")
            return browser.build_menu_embed(), browser

        if act == "search":
            return await self._handle_search(channel=channel, query=query or name or filename)

        if act == "view":
            resolved_num = case_number if case_number is not None else _parse_case_number(query)
            return await self._handle_view(channel=channel, case_number=resolved_num, query=query)

        if case_number is None or case_number < 1:
            return (
                make_embed(
                    f"{E_WARNING} Invalid Case Number",
                    f"{E_INFO} Provide a valid positive integer for the case number.",
                    XM_WARNING,
                ),
                None,
            )

        if act == "create":
            return await self._handle_create(
                channel=channel,
                actor=actor,
                case_number=case_number,
                name=name,
                filename=filename,
                content=content,
                image=image,
            )

        if act == "edit":
            return await self._handle_edit(
                channel=channel,
                actor=actor,
                case_number=case_number,
                name=name,
                filename=filename,
                content=content,
                image=image,
            )

        return await self._handle_delete(channel=channel, case_number=case_number)

    @commands.command(name="note")
    async def note_prefix(
        self,
        ctx: commands.Context,
        first_arg: str | None = None,
        *,
        rest: str | None = None,
    ):
        """
        Usage:
          !note                                      -> Opens 10-per-page note menu
          !note search <query>                       -> Searches notes by case ID, name, filename, or text
          !note view <case_number or name>           -> Views a note or opens matching menu
          !note create <case_num> <name> | <text>    -> Creates a note (supports attachment & optional | file.ext)
          !note edit <case_num> <name> | <text>      -> Edits a note (supports attachment & optional | file.ext)
          !note delete <case_num>                    -> Deletes a note
          !note <case_num or name>                   -> Quick lookup by case number or note name
        """
        image = ctx.message.attachments[0] if ctx.message.attachments else None

        if first_arg is None:
            embed, view = await self._execute_note_action(actor=ctx.author, action="menu")
            await ctx.send(embed=embed, view=view)
            return

        sub = first_arg.strip().lower()
        tail = (rest or "").strip()

        if sub in {"search", "find"}:
            embed, view = await self._execute_note_action(
                actor=ctx.author, action="search", query=tail
            )
            await ctx.send(embed=embed, view=view)
            return

        if sub in {"view", "get", "read"}:
            c_num = _parse_case_number(tail) if tail and tail.isdigit() else None
            embed, view = await self._execute_note_action(
                actor=ctx.author,
                action="view",
                case_number=c_num,
                query=tail if c_num is None else None,
            )
            await ctx.send(embed=embed, view=view)
            return

        if sub in {"create", "add", "edit", "update", "delete", "del", "remove"}:
            norm_act = (
                "create"
                if sub in {"create", "add"}
                else ("edit" if sub in {"edit", "update"} else "delete")
            )
            parts = tail.split(maxsplit=1)
            if not parts:
                await ctx.send(
                    embed=make_embed(
                        f"{E_WARNING} Invalid Syntax",
                        f"{E_INFO} Usage: `!note {norm_act} <case_number> [name] | [filename] | [content]`",
                        XM_WARNING,
                    )
                )
                return

            c_num = _parse_case_number(parts[0])
            if c_num is None:
                await ctx.send(
                    embed=make_embed(
                        f"{E_WARNING} Invalid Case Number",
                        f"{E_INFO} Provide a valid positive integer for the case number.",
                        XM_WARNING,
                    )
                )
                return

            payload = parts[1].strip() if len(parts) > 1 else ""
            # Supports: <name> | <content>  OR  <name> | <filename> | <content>
            segments = [s.strip() for s in payload.split("|")] if payload else []
            note_name: str | None = None
            note_filename: str | None = None
            note_content: str | None = None

            if len(segments) >= 3:
                note_name = segments[0] or None
                note_filename = segments[1] or None
                note_content = " | ".join(segments[2:])
            elif len(segments) == 2:
                note_name = segments[0] or None
                note_content = segments[1]
            elif len(segments) == 1 and segments[0]:
                note_name = segments[0]

            embed, view = await self._execute_note_action(
                actor=ctx.author,
                action=norm_act,
                case_number=c_num,
                name=note_name,
                filename=note_filename,
                content=note_content,
                image=image,
            )
            await ctx.send(embed=embed, view=view)
            return

        # Direct lookup by case number or note name (e.g. !note 5 or !note Incident Report)
        full_lookup = f"{first_arg} {tail}".strip()
        c_num = _parse_case_number(full_lookup) if full_lookup.isdigit() else None
        embed, view = await self._execute_note_action(
            actor=ctx.author,
            action="view",
            case_number=c_num,
            query=full_lookup if c_num is None else None,
        )
        await ctx.send(embed=embed, view=view)

    @note_prefix.error
    async def note_prefix_error(self, ctx: commands.Context, error):
        if isinstance(error, (commands.MissingRequiredArgument, commands.BadArgument)):
            await ctx.send(
                embed=make_embed(
                    f"{E_WARNING} Invalid Syntax",
                    f"{E_INFO} Usage: `!note` (menu) | `!note search <query>` | `!note <create|edit|delete|view> <case_number> ...`",
                    XM_WARNING,
                )
            )
        elif isinstance(error, commands.CheckFailure):
            return
        else:
            raise error

    @app_commands.command(
        name="note",
        description="Open the case note menu, search by ID or name, or create/edit/delete/view notes.",
    )
    @app_commands.allowed_installs(guilds=True, users=True)
    @app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
    @app_commands.describe(
        action="Action to perform (leave blank for the 10-per-page menu)",
        case_number="Case number (required for create/edit/delete, optional for view)",
        name="Note name/title (for create/edit)",
        filename="Filename such as report.txt or evidence.md (for create/edit)",
        content="Note text content (for create/edit)",
        query="Search or lookup by Case ID, name, filename, or keyword",
        image="Optional image attachment to store with the note",
    )
    @app_commands.choices(
        action=[
            app_commands.Choice(name="menu", value="menu"),
            app_commands.Choice(name="view", value="view"),
            app_commands.Choice(name="search", value="search"),
            app_commands.Choice(name="create", value="create"),
            app_commands.Choice(name="edit", value="edit"),
            app_commands.Choice(name="delete", value="delete"),
        ]
    )
    async def note_slash(
        self,
        interaction: discord.Interaction,
        action: app_commands.Choice[str] | None = None,
        case_number: int | None = None,
        name: str | None = None,
        filename: str | None = None,
        content: str | None = None,
        query: str | None = None,
        image: discord.Attachment | None = None,
    ):
        await interaction.response.defer(ephemeral=False)
        chosen_action = action.value if action is not None else "menu"
        embed, view = await self._execute_note_action(
            actor=interaction.user,
            action=chosen_action,
            case_number=case_number,
            name=name,
            filename=filename,
            content=content,
            query=query,
            image=image,
        )
        if view is not None:
            await interaction.followup.send(embed=embed, view=view, ephemeral=False)
        else:
            await interaction.followup.send(embed=embed, ephemeral=False)


async def setup(bot: commands.Bot):
    await bot.add_cog(Note(bot))
