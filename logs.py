from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import io
import re
from typing import Any

import discord
from discord import app_commands
from discord.ext import commands

import main as xm

LOG_CHANNEL_ID = 1579900596931141754
STAFF_FORUM_CHANNEL_ID = 1579904543905284196
STAFF_THREAD_ID = 1579906177527980124

# Optional ignore lists (mirroring Ignored Channels / Ignored Roles)
IGNORED_CHANNEL_IDS: set[int] = {
    LOG_CHANNEL_ID,
}
IGNORED_ROLE_IDS: set[int] = set()

LOGS_PER_PAGE = 5
DEFAULT_SCAN_LIMIT = 750
DEEP_SCAN_LIMIT = 10000

XM_RED = getattr(xm, "XM_PRIMARY", discord.Color.from_rgb(200, 25, 35))
XM_RED_DARK = getattr(xm, "XM_ERROR", discord.Color.from_rgb(136, 18, 24))
XM_RED_WARN = getattr(xm, "XM_WARNING", discord.Color.from_rgb(218, 165, 32))

LOG_TYPE_CHOICES: list[tuple[str, str]] = [
    ("All Logs", "all"),
    ("Message Delete", "message_delete"),
    ("Image Delete", "image_delete"),
    ("Bulk Delete", "bulk_delete"),
    ("Message Edit", "message_edit"),
    ("Invite Events", "invite"),
    ("Moderator Commands", "mod_command"),
    ("Member Join", "member_join"),
    ("Member Leave", "member_leave"),
    ("Member Update", "member_update"),
    ("Ban / Unban", "ban"),
    ("Role Events", "role"),
    ("Channel Events", "channel"),
    ("Thread Events", "thread"),
    ("Emoji / Sticker", "emoji_sticker"),
    ("Voice Events", "voice"),
    ("Webhook / Integration", "webhook_integration"),
    ("Scheduled Events / Stage", "event_stage"),
    ("Guild / Bot Events", "guild"),
]

DANGEROUS_CATEGORIES: set[str] = {
    "bulk_delete",
    "ban",
    "role",
    "channel",
    "webhook_integration",
    "guild",
    "member_leave",
    "member_update",
}

DANGEROUS_KEYWORDS: tuple[str, ...] = (
    "ban",
    "unban",
    "kick",
    "prune",
    "bulk delete",
    "timeout",
    "role created",
    "role deleted",
    "role updated",
    "channel created",
    "channel deleted",
    "channel updated",
    "webhook",
    "integration",
    "guild updated",
    "bot removed",
    "left server",
    "permission",
    "administrator",
)

DANGEROUS_COMMANDS: set[str] = {
    "ban",
    "unban",
    "kick",
    "mute",
    "unmute",
    "timeout",
    "untimeout",
    "purge",
    "clear",
    "lock",
    "unlock",
    "denyserver",
    "mod",
}

IMAGE_EXTENSIONS: tuple[str, ...] = (
    ".png",
    ".jpg",
    ".jpeg",
    ".gif",
    ".webp",
    ".bmp",
    ".tiff",
)


@dataclass
class LogEntryRecord:
    log_type: str
    title: str
    summary: str
    raw_text: str
    user_ids: set[int]
    guild_id: int | None
    is_dangerous: bool
    timestamp_text: str
    jump_url: str | None = None
    matched_patterns: list[str] | None = None


def _get_owner_uid() -> int:
    val = getattr(xm, "OWNER_ID", 1192929013669298319)
    return int(val)


def _is_bot_owner(user_id: int | None) -> bool:
    return user_id is not None and user_id == _get_owner_uid()


def _extract_snowflakes(text: str) -> list[int]:
    seen: set[int] = set()
    ids: list[int] = []
    for match in re.findall(r"\b\d{17,20}\b", text or ""):
        uid = int(match)
        if uid not in seen:
            seen.add(uid)
            ids.append(uid)
    return ids


def _truncate(text: str | None, limit: int = 900) -> str:
    if not text:
        return "*None*"
    cleaned = text.strip()
    if not cleaned:
        return "*Empty*"
    if len(cleaned) <= limit:
        return cleaned
    return f"{cleaned[: limit - 3]}..."


def _format_user(user: discord.abc.User | None, user_id: int | None = None) -> str:
    if user is not None:
        return f"{user.mention} (`{user}` • `{user.id}`)"
    if user_id is not None:
        return f"<@{user_id}> (`{user_id}`)"
    return "*Unknown User*"


def _format_channel(channel: Any) -> str:
    if channel is None:
        return "*Unknown Channel*"
    mention = getattr(channel, "mention", None)
    name = getattr(channel, "name", None) or str(channel)
    cid = getattr(channel, "id", "N/A")
    if mention:
        return f"{mention} (`{name}` • `{cid}`)"
    return f"`{name}` (`{cid}`)"


def _is_ignored_channel(channel: Any) -> bool:
    if channel is None:
        return False
    cid = getattr(channel, "id", None)
    if cid in IGNORED_CHANNEL_IDS:
        return True
    parent_id = getattr(channel, "parent_id", None)
    if parent_id in IGNORED_CHANNEL_IDS:
        return True
    category_id = getattr(channel, "category_id", None)
    if category_id in IGNORED_CHANNEL_IDS:
        return True
    return False


def _is_ignored_member(member: Any) -> bool:
    if not isinstance(member, discord.Member) or not IGNORED_ROLE_IDS:
        return False
    return any(r.id in IGNORED_ROLE_IDS for r in member.roles)


def _is_image_attachment(att: discord.Attachment) -> bool:
    if att.content_type and att.content_type.lower().startswith("image/"):
        return True
    lowered = (att.filename or "").lower()
    return lowered.endswith(IMAGE_EXTENSIONS)


def _parse_keyword_patterns(raw_keywords: str | None) -> list[tuple[str, re.Pattern[str]]]:
    """
    Parse comma- or pipe-separated keywords/patterns into compiled case-insensitive matchers.
    Supports plain keywords/phrases as well as explicit `re:...` regex patterns.
    """
    if not raw_keywords or not raw_keywords.strip():
        return []
    tokens = [t.strip() for t in re.split(r"[,|]", raw_keywords) if t.strip()]
    compiled: list[tuple[str, re.Pattern[str]]] = []
    for tok in tokens:
        if tok.lower().startswith("re:"):
            expr = tok[3:].strip()
            try:
                compiled.append((tok, re.compile(expr, re.IGNORECASE | re.DOTALL)))
            except re.error:
                compiled.append((tok, re.compile(re.escape(tok), re.IGNORECASE)))
        else:
            compiled.append((tok, re.compile(re.escape(tok), re.IGNORECASE)))
    return compiled


def _recognize_patterns(text: str, patterns: list[tuple[str, re.Pattern[str]]]) -> list[str]:
    if not patterns:
        return []
    hits: list[str] = []
    for label, regex in patterns:
        found = regex.findall(text or "")
        if found:
            sample = found[0] if isinstance(found[0], str) else str(found[0])
            sample_clean = _truncate(sample.replace("\n", " "), 40)
            hits.append(f"`{label}` → `{sample_clean}`")
    return hits


async def _resolve_log_destination(bot: commands.Bot) -> discord.abc.Messageable:
    """Resolve channel/thread 1579900596931141754 directly without caching logs."""
    channel = bot.get_channel(LOG_CHANNEL_ID)
    if channel is None:
        channel = await bot.fetch_channel(LOG_CHANNEL_ID)
    if isinstance(channel, discord.Thread) and channel.archived:
        await channel.edit(archived=False)
    if not isinstance(channel, discord.abc.Messageable):
        raise RuntimeError(f"Log destination `{LOG_CHANNEL_ID}` is not messageable.")
    return channel


async def _resolve_staff_thread(bot: commands.Bot) -> discord.Thread | discord.abc.Messageable:
    """Resolve the staff list thread inside forum/channel 1579904543905284196."""
    thread = bot.get_channel(STAFF_THREAD_ID)
    if thread is None:
        try:
            thread = await bot.fetch_channel(STAFF_THREAD_ID)
        except discord.NotFound:
            parent = bot.get_channel(STAFF_FORUM_CHANNEL_ID) or await bot.fetch_channel(
                STAFF_FORUM_CHANNEL_ID
            )
            if isinstance(parent, (discord.ForumChannel, discord.TextChannel)):
                for active in getattr(parent, "threads", []):
                    if active.id == STAFF_THREAD_ID:
                        thread = active
                        break
                if thread is None and isinstance(parent, discord.TextChannel):
                    async for archived in parent.archived_threads(limit=50):
                        if archived.id == STAFF_THREAD_ID:
                            thread = archived
                            break
    if thread is None:
        raise RuntimeError(
            f"Unable to find staff thread `{STAFF_THREAD_ID}` in channel `{STAFF_FORUM_CHANNEL_ID}`."
        )
    if isinstance(thread, discord.Thread) and thread.archived:
        await thread.edit(archived=False)
    return thread


async def fetch_staff_user_ids(bot: commands.Bot) -> set[int]:
    """Read live staff IDs from forum 1579904543905284196 -> thread 1579906177527980124."""
    staff_ids: set[int] = {_get_owner_uid()}

    thread = await _resolve_staff_thread(bot)
    cache_messages: list[discord.Message] = []
    all_messages: list[discord.Message] = []

    async for msg in thread.history(limit=50, oldest_first=False):
        all_messages.append(msg)
        if "STAFF ACCESS CACHE" in (msg.content or "").upper():
            cache_messages.append(msg)

    targets = cache_messages if cache_messages else all_messages
    for msg in targets:
        for uid in _extract_snowflakes(msg.content or ""):
            staff_ids.add(uid)
        for emb in msg.embeds:
            parts = [emb.title or "", emb.description or ""]
            for field in emb.fields:
                parts.append(field.name or "")
                parts.append(field.value or "")
            for uid in _extract_snowflakes("\n".join(parts)):
                staff_ids.add(uid)

    return staff_ids


async def is_staff_member(bot: commands.Bot, user_id: int | None) -> bool:
    if user_id is None:
        return False
    if _is_bot_owner(user_id):
        return True
    try:
        staff_ids = await fetch_staff_user_ids(bot)
        return user_id in staff_ids
    except Exception as exc:
        print(f"[LOGS STAFF CHECK ERROR] {exc}")
        return False


def _xm_log_embed(
    title: str,
    description: str,
    fields: list[tuple[str, str, bool]] | None = None,
    *,
    dangerous: bool = False,
    warning: bool = False,
    footer_note: str | None = None,
) -> discord.Embed:
    if dangerous:
        color = XM_RED_DARK
    elif warning:
        color = XM_RED_WARN
    else:
        color = XM_RED

    embed = discord.Embed(
        title=title,
        description=description,
        color=color,
        timestamp=datetime.now(timezone.utc),
    )
    if fields:
        for name, value, inline in fields:
            embed.add_field(name=name, value=_truncate(value, 1024), inline=inline)
    base_footer = "X Management • Audit & Event Log System"
    embed.set_footer(text=f"{base_footer} • {footer_note}" if footer_note else base_footer)
    return embed


class LogPaginationView(discord.ui.View):
    """Paginated view showing 5 log entries per page."""

    def __init__(
        self,
        entries: list[LogEntryRecord],
        requester_id: int,
        header_title: str,
        filter_label: str,
        scan_scope_label: str,
    ):
        super().__init__(timeout=180)
        self.entries = entries
        self.requester_id = requester_id
        self.header_title = header_title
        self.filter_label = filter_label
        self.scan_scope_label = scan_scope_label
        self.page = 0
        self.total_pages = max(1, (len(entries) + LOGS_PER_PAGE - 1) // LOGS_PER_PAGE)
        self._sync_buttons()

    def _sync_buttons(self) -> None:
        self.prev_button.disabled = self.page <= 0
        self.next_button.disabled = self.page >= self.total_pages - 1

    def build_page_embed(self) -> discord.Embed:
        start = self.page * LOGS_PER_PAGE
        end = start + LOGS_PER_PAGE
        slice_entries = self.entries[start:end]

        if not slice_entries:
            return _xm_log_embed(
                self.header_title,
                f"No matching logs found in <#{LOG_CHANNEL_ID}> for **{self.filter_label}**.",
                fields=[
                    ("Scan Scope", self.scan_scope_label, True),
                    ("Total Matches", "`0`", True),
                ],
                footer_note=f"Page {self.page + 1}/{self.total_pages} • 0 Matches",
            )

        lines: list[str] = []
        for idx, item in enumerate(slice_entries, start=start + 1):
            danger_tag = " `DANGEROUS`" if item.is_dangerous else ""
            jump_part = f" • [Jump]({item.jump_url})" if item.jump_url else ""
            pattern_line = ""
            if item.matched_patterns:
                pattern_line = f"\n🔎 **Pattern Matches:** {', '.join(item.matched_patterns)}"
            lines.append(
                f"**{idx}. {item.title}**{danger_tag} • {item.timestamp_text}{jump_part}\n"
                f"{_truncate(item.summary, 240)}{pattern_line}"
            )

        return _xm_log_embed(
            self.header_title,
            "\n\n".join(lines),
            fields=[
                ("Active Filter", self.filter_label, True),
                ("Scan Scope", self.scan_scope_label, True),
                ("Showing", f"`{start + 1}–{min(end, len(self.entries))}` of `{len(self.entries)}`", True),
            ],
            dangerous=any(x.is_dangerous for x in slice_entries),
            footer_note=f"Page {self.page + 1}/{self.total_pages}",
        )

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        uid = interaction.user.id if interaction.user else None
        if uid != self.requester_id:
            await interaction.response.send_message(
                embed=_xm_log_embed(
                    "Controls Restricted",
                    "Only the staff member who opened this log menu can paginate it.",
                    dangerous=True,
                ),
                ephemeral=True,
            )
            return False
        return True

    @discord.ui.button(label="Previous", style=discord.ButtonStyle.danger, emoji="◀️")
    async def prev_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        if self.page > 0:
            self.page -= 1
        self._sync_buttons()
        await interaction.response.edit_message(embed=self.build_page_embed(), view=self)

    @discord.ui.button(label="Next", style=discord.ButtonStyle.danger, emoji="▶️")
    async def next_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        if self.page < self.total_pages - 1:
            self.page += 1
        self._sync_buttons()
        await interaction.response.edit_message(embed=self.build_page_embed(), view=self)


class Logs(commands.Cog):
    """Dyno-style comprehensive event logger and live log channel reader for X Management."""

    def __init__(self, bot: commands.Bot):
        self.bot = bot

    # -----------------------------------------------------------------------
    # Write Path: Always send directly to LOG_CHANNEL_ID (never cached)
    # -----------------------------------------------------------------------

    async def _dispatch_log(
        self,
        log_type: str,
        title: str,
        description: str,
        fields: list[tuple[str, str, bool]] | None = None,
        *,
        user_ids: list[int | None] | None = None,
        guild_id: int | None = None,
        dangerous: bool = False,
        files: list[discord.File] | None = None,
    ) -> None:
        try:
            dest = await _resolve_log_destination(self.bot)
        except Exception as exc:
            print(f"[X MANAGEMENT | LOG CHANNEL ERROR] {exc}")
            return

        clean_uids = [u for u in (user_ids or []) if isinstance(u, int)]
        meta_lines = [f"`Type: {log_type}`", f"`Dangerous: {'YES' if dangerous else 'NO'}`"]
        if guild_id is not None:
            meta_lines.append(f"`Guild: {guild_id}`")
        if clean_uids:
            meta_lines.append("Users: " + ", ".join(f"<@{u}> (`{u}`)" for u in dict.fromkeys(clean_uids)))

        all_fields = list(fields or [])
        all_fields.append(("Log Metadata", " • ".join(meta_lines), False))

        embed = _xm_log_embed(
            title=f"X Management • {title}",
            description=description,
            fields=all_fields,
            dangerous=dangerous,
        )
        try:
            if files:
                await dest.send(embed=embed, files=files)
            else:
                await dest.send(embed=embed)
        except Exception as exc:
            print(f"[X MANAGEMENT | LOG SEND ERROR] ({log_type}) {exc}")

    async def _fetch_audit_actor(
        self,
        guild: discord.Guild | None,
        action: discord.AuditLogAction,
        target_id: int | None = None,
    ) -> discord.User | discord.Member | None:
        if guild is None or not guild.me.guild_permissions.view_audit_log:
            return None
        try:
            async for entry in guild.audit_logs(limit=5, action=action):
                if target_id is None or getattr(entry.target, "id", None) == target_id:
                    return entry.user
        except Exception:
            return None
        return None

    # -----------------------------------------------------------------------
    # Read Path: Read directly from LOG_CHANNEL_ID on demand (never cached)
    # -----------------------------------------------------------------------

    def _parse_message_to_record(self, msg: discord.Message) -> LogEntryRecord | None:
        if not msg.embeds:
            return None
        emb = msg.embeds[0]
        raw_title = emb.title or "Log Event"
        clean_title = raw_title.removeprefix("X Management • ").strip()
        desc = emb.description or ""

        log_type = "general"
        is_dangerous = emb.color == XM_RED_DARK
        guild_id: int | None = None
        user_ids: set[int] = set()
        raw_chunks: list[str] = [clean_title, desc]

        for field in emb.fields:
            f_name = field.name or ""
            f_val = field.value or ""
            raw_chunks.append(f"{f_name}: {f_val}")

            m_type = re.search(r"Type:\s*([a-z0-9_]+)", f_val)
            if m_type:
                log_type = m_type.group(1)
            m_dang = re.search(r"Dangerous:\s*(YES|NO)", f_val)
            if m_dang and m_dang.group(1) == "YES":
                is_dangerous = True
            m_guild = re.search(r"Guild:\s*(\d{17,20})", f_val)
            if m_guild:
                guild_id = int(m_guild.group(1))
            for uid in _extract_snowflakes(f_val):
                if uid != guild_id:
                    user_ids.add(uid)

        for uid in _extract_snowflakes(desc):
            if uid != guild_id:
                user_ids.add(uid)

        if log_type in DANGEROUS_CATEGORIES:
            is_dangerous = True
        lowered_blob = f"{clean_title} {desc}".lower()
        if any(kw in lowered_blob for kw in DANGEROUS_KEYWORDS):
            is_dangerous = True

        ts = msg.created_at
        ts_text = f"<t:{int(ts.timestamp())}:R>"

        summary_bits = [desc]
        for field in emb.fields:
            if field.name == "Log Metadata":
                continue
            summary_bits.append(f"**{field.name}:** {_truncate(field.value, 140)}")

        return LogEntryRecord(
            log_type=log_type,
            title=clean_title,
            summary=" | ".join(b for b in summary_bits if b),
            raw_text="\n".join(raw_chunks),
            user_ids=user_ids,
            guild_id=guild_id,
            is_dangerous=is_dangerous,
            timestamp_text=ts_text,
            jump_url=msg.jump_url,
        )

    async def query_live_logs(
        self,
        *,
        log_type: str | None = None,
        user: discord.abc.User | None = None,
        dangerous: bool = False,
        guild_id: int | None = None,
        scan_limit: int = DEFAULT_SCAN_LIMIT,
        keywords: str | None = None,
    ) -> list[LogEntryRecord]:
        """Fetch and filter log entries straight from LOG_CHANNEL_ID without caching."""
        dest = await _resolve_log_destination(self.bot)
        compiled_patterns = _parse_keyword_patterns(keywords)
        records: list[LogEntryRecord] = []

        async for msg in dest.history(limit=scan_limit, oldest_first=False):
            rec = self._parse_message_to_record(msg)
            if rec is None:
                continue
            if guild_id is not None and rec.guild_id is not None and rec.guild_id != guild_id:
                continue
            if log_type and log_type != "all" and rec.log_type != log_type:
                continue
            if user is not None and user.id not in rec.user_ids:
                continue
            if dangerous and not rec.is_dangerous:
                continue
            if compiled_patterns:
                hits = _recognize_patterns(rec.raw_text, compiled_patterns)
                if not hits:
                    continue
                rec.matched_patterns = hits
            records.append(rec)

        return records

    # -----------------------------------------------------------------------
    # /log and !log Commands (Staff-Only; Deep History & Pattern Search Owner-Only)
    # -----------------------------------------------------------------------

    async def _run_log_query(
        self,
        *,
        requester_id: int,
        guild_id: int | None,
        log_type: str | None,
        user: discord.abc.User | None,
        dangerous: bool,
        deep_history: bool = False,
        keywords: str | None = None,
    ) -> tuple[list[discord.Embed], LogPaginationView | None]:
        is_owner = _is_bot_owner(requester_id)

        if (deep_history or (keywords and keywords.strip())) and not is_owner:
            return (
                [
                    _xm_log_embed(
                        "Owner Access Required",
                        f"Deep historical scans and keyword/pattern searches are restricted exclusively to `{_get_owner_uid()}`.",
                        dangerous=True,
                    )
                ],
                None,
            )

        if keywords and keywords.strip() and user is None:
            return (
                [
                    _xm_log_embed(
                        "Target User Required for Pattern Search",
                        "Specify a target `user` along with `keywords` so the pattern recognizer can scan that user's logs.",
                        warning=True,
                    )
                ],
                None,
            )

        normalized_type = (log_type or "all").strip().lower()
        valid_keys = {k for _, k in LOG_TYPE_CHOICES}
        if normalized_type not in valid_keys:
            return (
                [
                    _xm_log_embed(
                        "Invalid Log Type",
                        f"Unknown log type `{log_type}`. Choose one of: "
                        + ", ".join(f"`{k}`" for _, k in LOG_TYPE_CHOICES),
                        dangerous=True,
                    )
                ],
                None,
            )

        scan_limit = DEEP_SCAN_LIMIT if deep_history else DEFAULT_SCAN_LIMIT
        scan_scope_label = (
            f"Deep Scan (up to `{scan_limit}` msgs)"
            if deep_history
            else f"Standard Menu (up to `{DEFAULT_SCAN_LIMIT}` msgs)"
        )

        embeds_to_send: list[discord.Embed] = []
        if deep_history:
            embeds_to_send.append(
                _xm_log_embed(
                    "Deep Historical Scan Warning",
                    f"⚠️ **Warning:** Deep historical scan enabled (`up to {DEEP_SCAN_LIMIT} messages`). "
                    "Reading deep history from Discord takes a **long time** and may hit API rate limits.",
                    warning=True,
                )
            )

        filters: list[str] = []
        if normalized_type != "all":
            filters.append(f"Type: `{normalized_type}`")
        if user is not None:
            filters.append(f"User: {user.mention} (`{user.id}`)")
        if dangerous:
            filters.append("Dangerous Actions Only: `True`")
        if keywords and keywords.strip():
            filters.append(f"Patterns/Keywords: `{keywords.strip()}`")
        filter_label = " • ".join(filters) if filters else "All Recent Logs"

        if keywords and keywords.strip() and user is not None:
            header_title = f"X Management • Pattern Match for {user}"
        elif user is not None and normalized_type == "all" and not dangerous:
            header_title = f"X Management • Recent Logs for {user}"
        elif dangerous:
            header_title = "X Management • Dangerous Action Logs"
        elif normalized_type != "all":
            header_title = f"X Management • {normalized_type.replace('_', ' ').title()} Logs"
        else:
            header_title = "X Management • Live Log Reader"

        try:
            entries = await self.query_live_logs(
                log_type=normalized_type,
                user=user,
                dangerous=dangerous,
                guild_id=guild_id,
                scan_limit=scan_limit,
                keywords=keywords,
            )
        except Exception as exc:
            embeds_to_send.append(
                _xm_log_embed(
                    "Log Channel Read Error",
                    f"Failed to read <#{LOG_CHANNEL_ID}>:\n```py\n{exc}\n```",
                    dangerous=True,
                )
            )
            return embeds_to_send, None

        view = LogPaginationView(
            entries=entries,
            requester_id=requester_id,
            header_title=header_title,
            filter_label=filter_label,
            scan_scope_label=scan_scope_label,
        )
        embeds_to_send.append(view.build_page_embed())
        return embeds_to_send, view

    @app_commands.command(
        name="log",
        description="Read live logs from the X Management log channel (Staff Only).",
    )
    @app_commands.describe(
        type="Filter logs by event type",
        user="Filter logs involving a specific user",
        dangerous="Show only dangerous / high-impact actions",
        deep_history="Owner only: scan deep history (up to 10,000 messages; takes a long time)",
        keywords="Owner only: comma-separated keywords or re: patterns to search in the selected user's logs",
    )
    @app_commands.choices(
        type=[app_commands.Choice(name=label, value=val) for label, val in LOG_TYPE_CHOICES]
    )
    async def log_slash(
        self,
        interaction: discord.Interaction,
        type: app_commands.Choice[str] | None = None,
        user: discord.User | None = None,
        dangerous: bool = False,
        deep_history: bool = False,
        keywords: str | None = None,
    ):
        uid = interaction.user.id if interaction.user else None
        if not await is_staff_member(self.bot, uid):
            await interaction.response.send_message(
                embed=_xm_log_embed(
                    "Staff Access Required",
                    "Only personnel listed in the **X Management** staff registry can access `/log`.",
                    dangerous=True,
                ),
                ephemeral=True,
            )
            return

        await interaction.response.defer(ephemeral=True)
        chosen_type = type.value if type else None
        embeds, view = await self._run_log_query(
            requester_id=uid,  # type: ignore[arg-type]
            guild_id=interaction.guild_id,
            log_type=chosen_type,
            user=user,
            dangerous=dangerous,
            deep_history=deep_history,
            keywords=keywords,
        )
        if view is not None:
            await interaction.followup.send(embeds=embeds, view=view, ephemeral=True)
        else:
            await interaction.followup.send(embeds=embeds, ephemeral=True)

    @commands.command(name="log")
    async def log_prefix(
        self,
        ctx: commands.Context,
        log_type: str | None = None,
        user: discord.User | None = None,
        dangerous: bool = False,
        deep_history: bool = False,
        *,
        keywords: str | None = None,
    ):
        """
        Prefix command:
        !log [type] [@user|id] [dangerous] [deep_history] [keywords...]
        """
        uid = ctx.author.id if ctx.author else None
        if not await is_staff_member(self.bot, uid):
            await ctx.send(
                embed=_xm_log_embed(
                    "Staff Access Required",
                    "Only personnel listed in the **X Management** staff registry can access `!log`.",
                    dangerous=True,
                )
            )
            return

        guild_id = ctx.guild.id if ctx.guild else None
        embeds, view = await self._run_log_query(
            requester_id=uid,  # type: ignore[arg-type]
            guild_id=guild_id,
            log_type=log_type,
            user=user,
            dangerous=dangerous,
            deep_history=deep_history,
            keywords=keywords,
        )
        if view is not None:
            await ctx.send(embeds=embeds, view=view)
        else:
            await ctx.send(embeds=embeds)

    # -----------------------------------------------------------------------
    # Message Events (Message Delete, Image Delete, Bulk Delete, Message Edit)
    # -----------------------------------------------------------------------

    @commands.Cog.listener()
    async def on_message_delete(self, message: discord.Message):
        if _is_ignored_channel(message.channel) or _is_ignored_member(message.author):
            return
        if message.author and message.author.bot and message.channel.id == LOG_CHANNEL_ID:
            return

        guild = message.guild
        guild_id = guild.id if guild else None
        actor = await self._fetch_audit_actor(
            guild,
            discord.AuditLogAction.message_delete,
            target_id=message.author.id if message.author else None,
        )

        image_attachments = [a for a in message.attachments if _is_image_attachment(a)]
        other_attachments = [a for a in message.attachments if a not in image_attachments]
        saved_files: list[discord.File] = []

        for img in image_attachments[:3]:
            try:
                data = await img.read()
                if len(data) <= 8 * 1024 * 1024:
                    saved_files.append(
                        discord.File(io.BytesIO(data), filename=f"deleted_{img.filename}")
                    )
            except Exception:
                pass

        other_info = (
            "\n".join(f"`{a.filename}` ({a.size} bytes)" for a in other_attachments)
            if other_attachments
            else "*None*"
        )
        uid_list = [
            message.author.id if message.author else None,
            actor.id if actor else None,
        ]

        await self._dispatch_log(
            "message_delete",
            "Message Deleted",
            f"A message in {_format_channel(message.channel)} was deleted.",
            fields=[
                ("Author", _format_user(message.author), True),
                ("Deleted By (Audit)", _format_user(actor) if actor else "*Self / Unknown*", True),
                ("Message ID", f"`{message.id}`", True),
                ("Content", _truncate(message.content, 1000), False),
                ("Other Attachments", _truncate(other_info, 500), False),
            ],
            user_ids=uid_list,
            guild_id=guild_id,
            dangerous=False,
            files=saved_files if saved_files else None,
        )

        if image_attachments:
            img_names = ", ".join(f"`{a.filename}`" for a in image_attachments)
            await self._dispatch_log(
                "image_delete",
                "Image Deleted",
                f"Image attachment(s) from {_format_user(message.author)} in {_format_channel(message.channel)} were deleted.",
                fields=[
                    ("Images", _truncate(img_names, 700), False),
                    ("Deleted By (Audit)", _format_user(actor) if actor else "*Self / Unknown*", True),
                    ("Message ID", f"`{message.id}`", True),
                ],
                user_ids=uid_list,
                guild_id=guild_id,
                dangerous=False,
            )

    @commands.Cog.listener()
    async def on_bulk_message_delete(self, messages: list[discord.Message]):
        if not messages:
            return
        first = messages[0]
        if _is_ignored_channel(first.channel):
            return
        guild = first.guild
        guild_id = guild.id if guild else None
        actor = await self._fetch_audit_actor(guild, discord.AuditLogAction.message_bulk_delete)
        authors = sorted({f"`{m.author}` (`{m.author.id}`)" for m in messages if m.author})
        preview = "\n".join(
            f"• `{m.author}`: {_truncate(m.content, 120)}" for m in messages[:8]
        )
        uid_list = [m.author.id for m in messages if m.author] + ([actor.id] if actor else [])
        await self._dispatch_log(
            "bulk_delete",
            "Bulk Messages Purged",
            f"**`{len(messages)}`** messages were bulk-deleted in {_format_channel(first.channel)}.",
            fields=[
                ("Purged By (Audit)", _format_user(actor) if actor else "*Unknown*", True),
                ("Message Count", f"`{len(messages)}`", True),
                ("Authors Involved", _truncate(", ".join(authors), 700), False),
                ("Sample Purged Messages", _truncate(preview, 900), False),
            ],
            user_ids=uid_list,
            guild_id=guild_id,
            dangerous=True,
        )

    @commands.Cog.listener()
    async def on_message_edit(self, before: discord.Message, after: discord.Message):
        if _is_ignored_channel(after.channel) or _is_ignored_member(after.author):
            return
        if after.author and after.author.bot:
            return
        guild = after.guild
        guild_id = guild.id if guild else None
        changes: list[str] = []
        if before.content != after.content:
            changes.append("Content edited")
        if before.pinned != after.pinned:
            changes.append(f"Pin state: `{before.pinned}` → `{after.pinned}`")
        if len(before.embeds) != len(after.embeds):
            changes.append(f"Embed count: `{len(before.embeds)}` → `{len(after.embeds)}`")
        if len(before.attachments) != len(after.attachments):
            changes.append(f"Attachment count: `{len(before.attachments)}` → `{len(after.attachments)}`")
        if not changes:
            return

        await self._dispatch_log(
            "message_edit",
            "Message Edited",
            f"A message by {_format_user(after.author)} in {_format_channel(after.channel)} was updated.\n[Jump to Message]({after.jump_url})",
            fields=[
                ("Changes Detected", ", ".join(f"`{c}`" for c in changes), False),
                ("Before", _truncate(before.content, 900), False),
                ("After", _truncate(after.content, 900), False),
            ],
            user_ids=[after.author.id if after.author else None],
            guild_id=guild_id,
            dangerous=False,
        )

    # -----------------------------------------------------------------------
    # Invites & Moderator Commands
    # -----------------------------------------------------------------------

    @commands.Cog.listener()
    async def on_invite_create(self, invite: discord.Invite):
        if _is_ignored_channel(invite.channel):
            return
        guild_id = invite.guild.id if invite.guild else None
        await self._dispatch_log(
            "invite",
            "Invite Created",
            f"Invite `{invite.code}` created for {_format_channel(invite.channel)}.",
            fields=[
                ("Created By", _format_user(invite.inviter), True),
                ("Max Uses", f"`{invite.max_uses or 'Unlimited'}`", True),
                ("Max Age", f"`{invite.max_age or 'Never expires'}`", True),
            ],
            user_ids=[invite.inviter.id if invite.inviter else None],
            guild_id=guild_id,
            dangerous=False,
        )

    @commands.Cog.listener()
    async def on_invite_delete(self, invite: discord.Invite):
        if _is_ignored_channel(invite.channel):
            return
        guild_id = invite.guild.id if invite.guild else None
        await self._dispatch_log(
            "invite",
            "Invite Deleted",
            f"Invite `{invite.code}` was deleted/revoked in {_format_channel(invite.channel)}.",
            guild_id=guild_id,
            dangerous=False,
        )

    @commands.Cog.listener()
    async def on_command_completion(self, ctx: commands.Context):
        if ctx.command is None:
            return
        if _is_ignored_channel(ctx.channel) or _is_ignored_member(ctx.author):
            return
        cmd_name = ctx.command.qualified_name
        guild_id = ctx.guild.id if ctx.guild else None
        is_dang = cmd_name.lower() in DANGEROUS_COMMANDS
        await self._dispatch_log(
            "mod_command",
            "Prefix Command Used",
            f"{_format_user(ctx.author)} executed `!{cmd_name}` in {_format_channel(ctx.channel)}.",
            fields=[("Command Input", _truncate(ctx.message.content, 700), False)],
            user_ids=[ctx.author.id if ctx.author else None],
            guild_id=guild_id,
            dangerous=is_dang,
        )

    @commands.Cog.listener()
    async def on_app_command_completion(
        self,
        interaction: discord.Interaction,
        command: app_commands.Command | app_commands.ContextMenu,
    ):
        if _is_ignored_channel(interaction.channel) or _is_ignored_member(interaction.user):
            return
        cmd_name = command.qualified_name
        guild_id = interaction.guild_id
        is_dang = cmd_name.lower() in DANGEROUS_COMMANDS
        opts = interaction.namespace.__dict__ if interaction.namespace else {}
        opts_str = ", ".join(f"{k}={v}" for k, v in opts.items()) if opts else "*None*"
        await self._dispatch_log(
            "mod_command",
            "Slash Command Used",
            f"{_format_user(interaction.user)} executed `/{cmd_name}` in {_format_channel(interaction.channel)}.",
            fields=[("Options", _truncate(opts_str, 700), False)],
            user_ids=[interaction.user.id if interaction.user else None],
            guild_id=guild_id,
            dangerous=is_dang,
        )

    # -----------------------------------------------------------------------
    # Member Events (Join, Leave, Role Add/Remove, Timeout, Nickname, Ban/Unban)
    # -----------------------------------------------------------------------

    @commands.Cog.listener()
    async def on_member_join(self, member: discord.Member):
        if _is_ignored_member(member):
            return
        created_ts = int(member.created_at.timestamp())
        await self._dispatch_log(
            "member_join",
            "Member Joined",
            f"{_format_user(member)} joined **{member.guild.name}**.",
            fields=[
                ("Account Created", f"<t:{created_ts}:F> (<t:{created_ts}:R>)", True),
                ("Member Count", f"`{member.guild.member_count}`", True),
            ],
            user_ids=[member.id],
            guild_id=member.guild.id,
            dangerous=False,
        )

    @commands.Cog.listener()
    async def on_member_remove(self, member: discord.Member):
        if _is_ignored_member(member):
            return
        kick_actor = await self._fetch_audit_actor(
            member.guild, discord.AuditLogAction.kick, target_id=member.id
        )
        roles = [r.mention for r in member.roles if r != member.guild.default_role]
        action_label = "Member Kicked / Left" if kick_actor else "Member Left"
        await self._dispatch_log(
            "member_leave",
            action_label,
            f"{_format_user(member)} left or was removed from **{member.guild.name}**.",
            fields=[
                ("Kicked By (Audit)", _format_user(kick_actor) if kick_actor else "*Voluntary / Unknown*", True),
                ("Member Count", f"`{member.guild.member_count}`", True),
                ("Roles Held", _truncate(", ".join(roles), 800) if roles else "*None*", False),
            ],
            user_ids=[member.id, kick_actor.id if kick_actor else None],
            guild_id=member.guild.id,
            dangerous=bool(kick_actor),
        )

    @commands.Cog.listener()
    async def on_member_update(self, before: discord.Member, after: discord.Member):
        if _is_ignored_member(after) and _is_ignored_member(before):
            return
        guild_id = after.guild.id
        actor = await self._fetch_audit_actor(
            after.guild, discord.AuditLogAction.member_update, target_id=after.id
        )

        if before.nick != after.nick:
            await self._dispatch_log(
                "member_update",
                "Nickname Changed",
                f"Nickname changed for {_format_user(after)}.",
                fields=[
                    ("Before", f"`{before.nick or before.name}`", True),
                    ("After", f"`{after.nick or after.name}`", True),
                    ("Updated By", _format_user(actor) if actor else "*Self / Unknown*", True),
                ],
                user_ids=[after.id, actor.id if actor else None],
                guild_id=guild_id,
                dangerous=False,
            )

        if before.roles != after.roles:
            role_actor = await self._fetch_audit_actor(
                after.guild, discord.AuditLogAction.member_role_update, target_id=after.id
            )
            added = [r for r in after.roles if r not in before.roles]
            removed = [r for r in before.roles if r not in after.roles]
            elevated = any(
                r.permissions.administrator
                or r.permissions.ban_members
                or r.permissions.kick_members
                or r.permissions.manage_roles
                or r.permissions.manage_guild
                for r in added
            )
            if added:
                await self._dispatch_log(
                    "member_update",
                    "Member Role Add",
                    f"Role(s) added to {_format_user(after)}.",
                    fields=[
                        ("Added Roles", ", ".join(r.mention for r in added), True),
                        ("Updated By", _format_user(role_actor) if role_actor else "*Unknown*", True),
                    ],
                    user_ids=[after.id, role_actor.id if role_actor else None],
                    guild_id=guild_id,
                    dangerous=elevated,
                )
            if removed:
                await self._dispatch_log(
                    "member_update",
                    "Member Role Remove",
                    f"Role(s) removed from {_format_user(after)}.",
                    fields=[
                        ("Removed Roles", ", ".join(r.mention for r in removed), True),
                        ("Updated By", _format_user(role_actor) if role_actor else "*Unknown*", True),
                    ],
                    user_ids=[after.id, role_actor.id if role_actor else None],
                    guild_id=guild_id,
                    dangerous=False,
                )

        if before.timed_out_until != after.timed_out_until:
            until_txt = (
                f"<t:{int(after.timed_out_until.timestamp())}:F>"
                if after.timed_out_until
                else "*Timeout Removed*"
            )
            await self._dispatch_log(
                "member_update",
                "Member Timeout",
                f"Communication timeout state changed for {_format_user(after)}.",
                fields=[
                    ("Timeout Until", until_txt, True),
                    ("Moderator (Audit)", _format_user(actor) if actor else "*Unknown*", True),
                ],
                user_ids=[after.id, actor.id if actor else None],
                guild_id=guild_id,
                dangerous=after.timed_out_until is not None,
            )

    @commands.Cog.listener()
    async def on_member_ban(self, guild: discord.Guild, user: discord.User | discord.Member):
        actor = await self._fetch_audit_actor(guild, discord.AuditLogAction.ban, target_id=user.id)
        await self._dispatch_log(
            "ban",
            "Member Ban",
            f"{_format_user(user)} was banned from **{guild.name}**.",
            fields=[
                ("Banned By (Audit)", _format_user(actor) if actor else "*Unknown*", True),
            ],
            user_ids=[user.id, actor.id if actor else None],
            guild_id=guild.id,
            dangerous=True,
        )

    @commands.Cog.listener()
    async def on_member_unban(self, guild: discord.Guild, user: discord.User):
        actor = await self._fetch_audit_actor(guild, discord.AuditLogAction.unban, target_id=user.id)
        await self._dispatch_log(
            "ban",
            "Member Unban",
            f"{_format_user(user)} was unbanned in **{guild.name}**.",
            fields=[
                ("Unbanned By (Audit)", _format_user(actor) if actor else "*Unknown*", True),
            ],
            user_ids=[user.id, actor.id if actor else None],
            guild_id=guild.id,
            dangerous=False,
        )

    # -----------------------------------------------------------------------
    # Role Events (Create, Delete, Update)
    # -----------------------------------------------------------------------

    @commands.Cog.listener()
    async def on_guild_role_create(self, role: discord.Role):
        actor = await self._fetch_audit_actor(role.guild, discord.AuditLogAction.role_create, role.id)
        await self._dispatch_log(
            "role",
            "Role Create",
            f"Role {role.mention} (`{role.name}` • `{role.id}`) was created.",
            fields=[("Created By", _format_user(actor) if actor else "*Unknown*", True)],
            user_ids=[actor.id if actor else None],
            guild_id=role.guild.id,
            dangerous=True,
        )

    @commands.Cog.listener()
    async def on_guild_role_delete(self, role: discord.Role):
        actor = await self._fetch_audit_actor(role.guild, discord.AuditLogAction.role_delete, role.id)
        await self._dispatch_log(
            "role",
            "Role Delete",
            f"Role `{role.name}` (`{role.id}`) was deleted.",
            fields=[("Deleted By", _format_user(actor) if actor else "*Unknown*", True)],
            user_ids=[actor.id if actor else None],
            guild_id=role.guild.id,
            dangerous=True,
        )

    @commands.Cog.listener()
    async def on_guild_role_update(self, before: discord.Role, after: discord.Role):
        actor = await self._fetch_audit_actor(after.guild, discord.AuditLogAction.role_update, after.id)
        diffs: list[str] = []
        if before.name != after.name:
            diffs.append(f"Name: `{before.name}` → `{after.name}`")
        if before.color != after.color:
            diffs.append(f"Color: `{before.color}` → `{after.color}`")
        if before.hoist != after.hoist:
            diffs.append(f"Hoisted: `{before.hoist}` → `{after.hoist}`")
        if before.mentionable != after.mentionable:
            diffs.append(f"Mentionable: `{before.mentionable}` → `{after.mentionable}`")
        perms_changed = before.permissions != after.permissions
        if perms_changed:
            diffs.append("Permissions modified")
        if not diffs:
            return
        await self._dispatch_log(
            "role",
            "Role Update",
            f"Role {after.mention} (`{after.id}`) was updated.",
            fields=[
                ("Changes", "\n".join(f"• {d}" for d in diffs), False),
                ("Updated By", _format_user(actor) if actor else "*Unknown*", True),
            ],
            user_ids=[actor.id if actor else None],
            guild_id=after.guild.id,
            dangerous=perms_changed,
        )

    # -----------------------------------------------------------------------
    # Channel & Thread Events (Create, Update, Delete)
    # -----------------------------------------------------------------------

    @commands.Cog.listener()
    async def on_guild_channel_create(self, channel: discord.abc.GuildChannel):
        if _is_ignored_channel(channel):
            return
        actor = await self._fetch_audit_actor(channel.guild, discord.AuditLogAction.channel_create, channel.id)
        await self._dispatch_log(
            "channel",
            "Channel Create",
            f"Channel {_format_channel(channel)} (`{type(channel).__name__}`) was created.",
            fields=[("Created By", _format_user(actor) if actor else "*Unknown*", True)],
            user_ids=[actor.id if actor else None],
            guild_id=channel.guild.id,
            dangerous=True,
        )

    @commands.Cog.listener()
    async def on_guild_channel_delete(self, channel: discord.abc.GuildChannel):
        if _is_ignored_channel(channel):
            return
        actor = await self._fetch_audit_actor(channel.guild, discord.AuditLogAction.channel_delete, channel.id)
        await self._dispatch_log(
            "channel",
            "Channel Delete",
            f"Channel `#{channel.name}` (`{channel.id}`) was deleted.",
            fields=[("Deleted By", _format_user(actor) if actor else "*Unknown*", True)],
            user_ids=[actor.id if actor else None],
            guild_id=channel.guild.id,
            dangerous=True,
        )

    @commands.Cog.listener()
    async def on_guild_channel_update(self, before: discord.abc.GuildChannel, after: discord.abc.GuildChannel):
        if _is_ignored_channel(after):
            return
        actor = await self._fetch_audit_actor(after.guild, discord.AuditLogAction.channel_update, after.id)
        diffs: list[str] = []
        if before.name != after.name:
            diffs.append(f"Name: `{before.name}` → `{after.name}`")
        if getattr(before, "topic", None) != getattr(after, "topic", None):
            diffs.append("Topic updated")
        if getattr(before, "nsfw", None) != getattr(after, "nsfw", None):
            diffs.append(f"NSFW: `{getattr(before, 'nsfw', None)}` → `{getattr(after, 'nsfw', None)}`")
        if getattr(before, "slowmode_delay", None) != getattr(after, "slowmode_delay", None):
            diffs.append(
                f"Slowmode: `{getattr(before, 'slowmode_delay', None)}s` → `{getattr(after, 'slowmode_delay', None)}s`"
            )
        if not diffs:
            return
        await self._dispatch_log(
            "channel",
            "Channel Update",
            f"Channel {_format_channel(after)} was updated.",
            fields=[
                ("Changes", "\n".join(f"• {d}" for d in diffs), False),
                ("Updated By", _format_user(actor) if actor else "*Unknown*", True),
            ],
            user_ids=[actor.id if actor else None],
            guild_id=after.guild.id,
            dangerous=False,
        )

    @commands.Cog.listener()
    async def on_thread_create(self, thread: discord.Thread):
        if _is_ignored_channel(thread):
            return
        await self._dispatch_log(
            "thread",
            "Thread Created",
            f"Thread {thread.mention} (`{thread.name}` • `{thread.id}`) created in {_format_channel(thread.parent)}.",
            user_ids=[thread.owner_id],
            guild_id=thread.guild.id,
            dangerous=False,
        )

    @commands.Cog.listener()
    async def on_thread_delete(self, thread: discord.Thread):
        if _is_ignored_channel(thread):
            return
        await self._dispatch_log(
            "thread",
            "Thread Deleted",
            f"Thread `{thread.name}` (`{thread.id}`) was deleted.",
            user_ids=[thread.owner_id],
            guild_id=thread.guild.id,
            dangerous=False,
        )

    @commands.Cog.listener()
    async def on_thread_update(self, before: discord.Thread, after: discord.Thread):
        if _is_ignored_channel(after):
            return
        diffs: list[str] = []
        if before.name != after.name:
            diffs.append(f"Name: `{before.name}` → `{after.name}`")
        if before.archived != after.archived:
            diffs.append(f"Archived: `{before.archived}` → `{after.archived}`")
        if before.locked != after.locked:
            diffs.append(f"Locked: `{before.locked}` → `{after.locked}`")
        if not diffs:
            return
        await self._dispatch_log(
            "thread",
            "Thread Updated",
            f"Thread {after.mention} (`{after.id}`) was updated.",
            fields=[("Changes", "\n".join(f"• {d}" for d in diffs), False)],
            user_ids=[after.owner_id],
            guild_id=after.guild.id,
            dangerous=False,
        )

    # -----------------------------------------------------------------------
    # Emoji & Sticker Events (Create, Name Change, Delete)
    # -----------------------------------------------------------------------

    @commands.Cog.listener()
    async def on_guild_emojis_update(
        self,
        guild: discord.Guild,
        before: list[discord.Emoji],
        after: list[discord.Emoji],
    ):
        before_ids = {e.id: e for e in before}
        after_ids = {e.id: e for e in after}
        added = [e.name for eid, e in after_ids.items() if eid not in before_ids]
        removed = [e.name for eid, e in before_ids.items() if eid not in after_ids]
        renamed = [
            f"`{before_ids[eid].name}` → `{e.name}`"
            for eid, e in after_ids.items()
            if eid in before_ids and before_ids[eid].name != e.name
        ]
        if added:
            await self._dispatch_log(
                "emoji_sticker",
                "Emoji Create",
                f"Emoji(s) added in **{guild.name}**: " + ", ".join(f"`:{n}:`" for n in added),
                guild_id=guild.id,
                dangerous=False,
            )
        if renamed:
            await self._dispatch_log(
                "emoji_sticker",
                "Emoji Name Change",
                f"Emoji name(s) changed in **{guild.name}**: " + ", ".join(renamed),
                guild_id=guild.id,
                dangerous=False,
            )
        if removed:
            await self._dispatch_log(
                "emoji_sticker",
                "Emoji Delete",
                f"Emoji(s) deleted in **{guild.name}**: " + ", ".join(f"`:{n}:`" for n in removed),
                guild_id=guild.id,
                dangerous=False,
            )

    @commands.Cog.listener()
    async def on_guild_stickers_update(
        self,
        guild: discord.Guild,
        before: list[discord.Sticker],
        after: list[discord.Sticker],
    ):
        before_ids = {s.id: s for s in before}
        after_ids = {s.id: s for s in after}
        added = [s.name for sid, s in after_ids.items() if sid not in before_ids]
        removed = [s.name for sid, s in before_ids.items() if sid not in after_ids]
        if not (added or removed):
            return
        await self._dispatch_log(
            "emoji_sticker",
            "Server Stickers Updated",
            f"Sticker list updated in **{guild.name}**.",
            fields=[
                ("Added", ", ".join(f"`{n}`" for n in added) if added else "*None*", True),
                ("Removed", ", ".join(f"`{n}`" for n in removed) if removed else "*None*", True),
            ],
            guild_id=guild.id,
            dangerous=False,
        )

    # -----------------------------------------------------------------------
    # Voice Events (Join, Leave, Move, State Changes)
    # -----------------------------------------------------------------------

    @commands.Cog.listener()
    async def on_voice_state_update(
        self,
        member: discord.Member,
        before: discord.VoiceState,
        after: discord.VoiceState,
    ):
        if _is_ignored_member(member):
            return
        if _is_ignored_channel(before.channel) and _is_ignored_channel(after.channel):
            return

        guild_id = member.guild.id
        if before.channel != after.channel:
            if before.channel is None and after.channel is not None:
                msg = f"{_format_user(member)} joined voice channel {_format_channel(after.channel)}."
                title = "Voice Channel Join"
            elif before.channel is not None and after.channel is None:
                msg = f"{_format_user(member)} left voice channel {_format_channel(before.channel)}."
                title = "Voice Channel Leave"
            else:
                msg = (
                    f"{_format_user(member)} moved from {_format_channel(before.channel)} "
                    f"to {_format_channel(after.channel)}."
                )
                title = "Voice Channel Move"
            await self._dispatch_log(
                "voice",
                title,
                msg,
                user_ids=[member.id],
                guild_id=guild_id,
                dangerous=False,
            )
            return

        flags: list[str] = []
        if before.self_mute != after.self_mute:
            flags.append(f"Self Mute: `{before.self_mute}` → `{after.self_mute}`")
        if before.self_deaf != after.self_deaf:
            flags.append(f"Self Deafen: `{before.self_deaf}` → `{after.self_deaf}`")
        if before.mute != after.mute:
            flags.append(f"Server Mute: `{before.mute}` → `{after.mute}`")
        if before.deaf != after.deaf:
            flags.append(f"Server Deafen: `{before.deaf}` → `{after.deaf}`")
        if before.self_stream != after.self_stream:
            flags.append(f"Streaming: `{before.self_stream}` → `{after.self_stream}`")
        if before.self_video != after.self_video:
            flags.append(f"Camera: `{before.self_video}` → `{after.self_video}`")

        if flags:
            await self._dispatch_log(
                "voice",
                "Voice State Updated",
                f"Voice state changed for {_format_user(member)} in {_format_channel(after.channel)}.",
                fields=[("Changes", "\n".join(f"• {f}" for f in flags), False)],
                user_ids=[member.id],
                guild_id=guild_id,
                dangerous=False,
            )

    # -----------------------------------------------------------------------
    # Webhook, Integration, Scheduled Event, Stage & Guild Events
    # -----------------------------------------------------------------------

    @commands.Cog.listener()
    async def on_webhooks_update(self, channel: discord.abc.GuildChannel):
        if _is_ignored_channel(channel):
            return
        actor = await self._fetch_audit_actor(channel.guild, discord.AuditLogAction.webhook_create)
        await self._dispatch_log(
            "webhook_integration",
            "Webhooks Updated",
            f"Webhooks were created, modified, or deleted in {_format_channel(channel)}.",
            fields=[("Recent Actor (Audit)", _format_user(actor) if actor else "*Unknown*", True)],
            user_ids=[actor.id if actor else None],
            guild_id=channel.guild.id,
            dangerous=True,
        )

    @commands.Cog.listener()
    async def on_integrations_update(self, guild: discord.Guild):
        await self._dispatch_log(
            "webhook_integration",
            "Integrations Updated",
            f"Integrations/apps were updated in **{guild.name}**.",
            guild_id=guild.id,
            dangerous=True,
        )

    @commands.Cog.listener()
    async def on_scheduled_event_create(self, event: discord.ScheduledEvent):
        await self._dispatch_log(
            "event_stage",
            "Scheduled Event Created",
            f"Event **`{event.name}`** (`{event.id}`) was scheduled in **{event.guild.name}**.",
            user_ids=[event.creator_id],
            guild_id=event.guild.id,
            dangerous=False,
        )

    @commands.Cog.listener()
    async def on_scheduled_event_delete(self, event: discord.ScheduledEvent):
        await self._dispatch_log(
            "event_stage",
            "Scheduled Event Deleted",
            f"Event **`{event.name}`** (`{event.id}`) was deleted.",
            user_ids=[event.creator_id],
            guild_id=event.guild.id,
            dangerous=False,
        )

    @commands.Cog.listener()
    async def on_stage_instance_create(self, stage_instance: discord.StageInstance):
        if _is_ignored_channel(stage_instance.channel):
            return
        await self._dispatch_log(
            "event_stage",
            "Stage Instance Started",
            f"Stage **`{stage_instance.topic}`** started in {_format_channel(stage_instance.channel)}.",
            guild_id=stage_instance.guild.id,
            dangerous=False,
        )

    @commands.Cog.listener()
    async def on_stage_instance_delete(self, stage_instance: discord.StageInstance):
        if _is_ignored_channel(stage_instance.channel):
            return
        await self._dispatch_log(
            "event_stage",
            "Stage Instance Ended",
            f"Stage **`{stage_instance.topic}`** ended in {_format_channel(stage_instance.channel)}.",
            guild_id=stage_instance.guild.id,
            dangerous=False,
        )

    @commands.Cog.listener()
    async def on_guild_update(self, before: discord.Guild, after: discord.Guild):
        actor = await self._fetch_audit_actor(after, discord.AuditLogAction.guild_update)
        diffs: list[str] = []
        if before.name != after.name:
            diffs.append(f"Name: `{before.name}` → `{after.name}`")
        if before.verification_level != after.verification_level:
            diffs.append(f"Verification: `{before.verification_level}` → `{after.verification_level}`")
        if before.explicit_content_filter != after.explicit_content_filter:
            diffs.append(
                f"Content Filter: `{before.explicit_content_filter}` → `{after.explicit_content_filter}`"
            )
        if not diffs:
            diffs.append("Server settings updated")
        await self._dispatch_log(
            "guild",
            "Guild Settings Updated",
            f"Server **{after.name}** (`{after.id}`) was updated.",
            fields=[
                ("Changes", "\n".join(f"• {d}" for d in diffs), False),
                ("Updated By", _format_user(actor) if actor else "*Unknown*", True),
            ],
            user_ids=[actor.id if actor else None],
            guild_id=after.id,
            dangerous=True,
        )

    @commands.Cog.listener()
    async def on_guild_join(self, guild: discord.Guild):
        await self._dispatch_log(
            "guild",
            "Bot Joined Guild",
            f"Joined server **{guild.name}** (`{guild.id}`) with `{guild.member_count}` members.",
            user_ids=[guild.owner_id],
            guild_id=guild.id,
            dangerous=False,
        )

    @commands.Cog.listener()
    async def on_guild_remove(self, guild: discord.Guild):
        await self._dispatch_log(
            "guild",
            "Bot Removed From Guild",
            f"Left or was removed from server **{guild.name}** (`{guild.id}`).",
            user_ids=[guild.owner_id],
            guild_id=guild.id,
            dangerous=True,
        )


async def setup(bot: commands.Bot):
    await bot.add_cog(Logs(bot))
