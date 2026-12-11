from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import io
from typing import Any

import discord
from discord import app_commands
from discord.ext import commands

import main as xm

LOG_CHANNEL_ID = 1579900596931141754

# Optional ignore lists (mirroring Ignored Channels / Ignored Roles)
IGNORED_CHANNEL_IDS: set[int] = {
    LOG_CHANNEL_ID,
}
IGNORED_ROLE_IDS: set[int] = set()

XM_RED = getattr(xm, "XM_PRIMARY", discord.Color.from_rgb(200, 25, 35))
XM_RED_DARK = getattr(xm, "XM_ERROR", discord.Color.from_rgb(136, 18, 24))

EMOJIS: dict[str, str] = getattr(
    xm,
    "EMOJIS",
    {
        "logs": "<:Logs:1580711812670816377>",
        "check": "<:Check:1580711789367136316>",
        "punishment": "<:Punishment:1580711743846486057>",
        "bot": "<:Bot:1580711701366710433>",
        "dev_feature": "<:DeveloperFeature:1580711523779612772>",
        "moderator": "<:Moderator:1580711496646926336>",
        "developer": "<:Developer:1580711454590640168>",
        "info": "<:Information:1580711347300081856>",
        "internet": "<:Internet:1580711327754625125>",
        "fire": "<:Fire:1580711296901320744>",
        "owner": "<:Owner:1580711269105672293>",
        "book": "<:Book:1580711250889805835>",
        "vip": "<:VIP:1580711203850813542>",
        "warning": "<:Warning:1580711137509380117>",
        "home": "<:Home:1580711118916161636>",
        "member": "<:Member:1580711100457164830>",
        "booster": "<:Booster:1580711081641508886>",
        "money": "<:Money:1580709538867183616>",
        "admin": "<:Administrator:1580711836913901588>",
        "mail": "<:Mail:1580949857286488135>",
        "database": "<:Database:1580949798410789020>",
        "copy": "<:Copy:1580949760632692947>",
        "notification": "<:Notification:1580949715132874783>",
        "yes": "<:Yes:1580714782728913006>",
        "maybe": "<:Maybe:1580714749467951259>",
        "no": "<:No:1580714703813091463>",
        "utility": "<:Utility:1580950270484021428>",
        "report": "<:Report:1580950238619770950>",
        "discord": "<:Discord:1580950206642520125>",
        "inactive": "<:Inactive:1580950146102075522>",
        "stats": "<:Statistics:1580950093107044412>",
        "webhook": "<:Webhook:1580950050962673804>",
        "active": "<:Active:1580950022881677352>",
        "server": "<:Server:1580949990245933077>",
        "settings": "<:Settings:1580949920733601842>",
    },
)

LOG_TYPE_EMOJIS: dict[str, str] = {
    "message_delete": EMOJIS["logs"],
    "image_delete": EMOJIS["logs"],
    "bulk_delete": EMOJIS["punishment"],
    "message_edit": EMOJIS["book"],
    "invite": EMOJIS["internet"],
    "mod_command": EMOJIS["moderator"],
    "member_join": EMOJIS["member"],
    "member_leave": EMOJIS["member"],
    "member_update": EMOJIS["member"],
    "ban": EMOJIS["punishment"],
    "role": EMOJIS["admin"],
    "channel": EMOJIS["server"],
    "thread": EMOJIS["book"],
    "emoji_sticker": EMOJIS["dev_feature"],
    "voice": EMOJIS["notification"],
    "webhook_integration": EMOJIS["webhook"],
    "event_stage": EMOJIS["notification"],
    "guild": EMOJIS["settings"],
}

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
        icon = EMOJIS["bot"] if getattr(user, "bot", False) else EMOJIS["member"]
        return f"{icon} {user.mention} (`{user}` • `{user.id}`)"
    if user_id is not None:
        return f"{EMOJIS['member']} <@{user_id}> (`{user_id}`)"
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


def _xm_log_embed(
    title: str,
    description: str,
    fields: list[tuple[str, str, bool]] | None = None,
    *,
    dangerous: bool = False,
) -> discord.Embed:
    embed = discord.Embed(
        title=title,
        description=description,
        color=XM_RED_DARK if dangerous else XM_RED,
        timestamp=datetime.now(timezone.utc),
    )
    if fields:
        for name, value, inline in fields:
            embed.add_field(name=name, value=_truncate(value, 1024), inline=inline)
    embed.set_footer(text="X Management • Audit & Event Log System")
    return embed


async def _resolve_log_destination(bot: commands.Bot) -> discord.abc.Messageable:
    channel = bot.get_channel(LOG_CHANNEL_ID)
    if channel is None:
        channel = await bot.fetch_channel(LOG_CHANNEL_ID)
    if isinstance(channel, discord.Thread) and channel.archived:
        try:
            await channel.edit(archived=False)
        except Exception:
            pass
    if not isinstance(channel, discord.abc.Messageable):
        raise RuntimeError(f"Log destination `{LOG_CHANNEL_ID}` is not messageable.")
    return channel


class Logs(commands.Cog):
    """Pure event logger dispatching server audit/activity events to LOG_CHANNEL_ID."""

    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self._queue: asyncio.Queue[tuple[str, discord.Embed, list[discord.File] | None]] = (
            asyncio.Queue(maxsize=2000)
        )
        self._worker_task: asyncio.Task[None] | None = None

    async def cog_load(self):
        self._worker_task = asyncio.create_task(self._dispatch_worker())

    async def cog_unload(self):
        if self._worker_task and not self._worker_task.done():
            self._worker_task.cancel()

    async def _dispatch_worker(self):
        while True:
            try:
                log_type, embed, files = await self._queue.get()
                try:
                    dest = await _resolve_log_destination(self.bot)
                    attempts = 0
                    while attempts < 4:
                        attempts += 1
                        try:
                            if files:
                                await dest.send(embed=embed, files=files)
                            else:
                                await dest.send(embed=embed)
                            break
                        except discord.HTTPException as exc:
                            if exc.status == 429:
                                wait_for = max(float(getattr(exc, "retry_after", 1.5) or 1.5), 0.5)
                                await asyncio.sleep(min(wait_for, 30.0))
                                continue
                            print(f"[X MANAGEMENT | LOG SEND ERROR] ({log_type}) {exc}")
                            break
                        except Exception as exc:
                            print(f"[X MANAGEMENT | LOG SEND ERROR] ({log_type}) {exc}")
                            break
                finally:
                    self._queue.task_done()
                # Pace burst logs slightly to prevent HTTP 429s
                await asyncio.sleep(0.25)
            except asyncio.CancelledError:
                break
            except Exception as exc:
                print(f"[X MANAGEMENT | LOG WORKER ERROR] {exc}")
                await asyncio.sleep(1.0)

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
        clean_uids = [u for u in (user_ids or []) if isinstance(u, int)]
        danger_badge = (
            f"{EMOJIS['warning']} `YES`" if dangerous else f"{EMOJIS['check']} `NO`"
        )
        meta_lines = [
            f"{EMOJIS['logs']} `Type: {log_type}`",
            f"Dangerous: {danger_badge}",
        ]
        if guild_id is not None:
            meta_lines.append(f"{EMOJIS['server']} `Guild: {guild_id}`")
        if clean_uids:
            meta_lines.append(
                f"{EMOJIS['member']} Users: "
                + ", ".join(f"<@{u}> (`{u}`)" for u in dict.fromkeys(clean_uids))
            )

        all_fields = list(fields or [])
        all_fields.append((f"{EMOJIS['database']} Log Metadata", " • ".join(meta_lines), False))

        category_icon = LOG_TYPE_EMOJIS.get(log_type, EMOJIS["logs"])
        title_prefix = (
            f"{EMOJIS['warning']} {category_icon}" if dangerous else category_icon
        )

        embed = _xm_log_embed(
            title=f"{title_prefix} X Management • {title}",
            description=description,
            fields=all_fields,
            dangerous=dangerous,
        )
        try:
            self._queue.put_nowait((log_type, embed, files))
        except asyncio.QueueFull:
            print(f"[X MANAGEMENT | LOG QUEUE FULL] Dropped {log_type} log.")

    async def _fetch_audit_actor(
        self,
        guild: discord.Guild | None,
        action: discord.AuditLogAction,
        target_id: int | None = None,
    ) -> discord.User | discord.Member | None:
        if guild is None or not guild.me.guild_permissions.view_audit_log:
            return None
        try:
            async for entry in guild.audit_logs(limit=3, action=action):
                if target_id is None or getattr(entry.target, "id", None) == target_id:
                    return entry.user
        except Exception:
            return None
        return None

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
                (f"{EMOJIS['member']} Author", _format_user(message.author), True),
                (f"{EMOJIS['moderator']} Deleted By (Audit)", _format_user(actor) if actor else "*Self / Unknown*", True),
                (f"{EMOJIS['info']} Message ID", f"`{message.id}`", True),
                (f"{EMOJIS['book']} Content", _truncate(message.content, 1000), False),
                (f"{EMOJIS['logs']} Other Attachments", _truncate(other_info, 500), False),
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
                    (f"{EMOJIS['logs']} Images", _truncate(img_names, 700), False),
                    (f"{EMOJIS['moderator']} Deleted By (Audit)", _format_user(actor) if actor else "*Self / Unknown*", True),
                    (f"{EMOJIS['info']} Message ID", f"`{message.id}`", True),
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
                (f"{EMOJIS['moderator']} Purged By (Audit)", _format_user(actor) if actor else "*Unknown*", True),
                (f"{EMOJIS['stats']} Message Count", f"`{len(messages)}`", True),
                (f"{EMOJIS['member']} Authors Involved", _truncate(", ".join(authors), 700), False),
                (f"{EMOJIS['logs']} Sample Purged Messages", _truncate(preview, 900), False),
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
            f"A message by {_format_user(after.author)} in {_format_channel(after.channel)} was updated.\n{EMOJIS['internet']} [Jump to Message]({after.jump_url})",
            fields=[
                (f"{EMOJIS['utility']} Changes Detected", ", ".join(f"`{c}`" for c in changes), False),
                (f"{EMOJIS['inactive']} Before", _truncate(before.content, 900), False),
                (f"{EMOJIS['active']} After", _truncate(after.content, 900), False),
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
                (f"{EMOJIS['member']} Created By", _format_user(invite.inviter), True),
                (f"{EMOJIS['stats']} Max Uses", f"`{invite.max_uses or 'Unlimited'}`", True),
                (f"{EMOJIS['info']} Max Age", f"`{invite.max_age or 'Never expires'}`", True),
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
            fields=[(f"{EMOJIS['utility']} Command Input", _truncate(ctx.message.content, 700), False)],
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
            fields=[(f"{EMOJIS['settings']} Options", _truncate(opts_str, 700), False)],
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
                (f"{EMOJIS['info']} Account Created", f"<t:{created_ts}:F> (<t:{created_ts}:R>)", True),
                (f"{EMOJIS['stats']} Member Count", f"`{member.guild.member_count}`", True),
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
                (f"{EMOJIS['punishment']} Kicked By (Audit)", _format_user(kick_actor) if kick_actor else "*Voluntary / Unknown*", True),
                (f"{EMOJIS['stats']} Member Count", f"`{member.guild.member_count}`", True),
                (f"{EMOJIS['admin']} Roles Held", _truncate(", ".join(roles), 800) if roles else "*None*", False),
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

        if before.nick != after.nick:
            await self._dispatch_log(
                "member_update",
                "Nickname Changed",
                f"Nickname changed for {_format_user(after)}.",
                fields=[
                    (f"{EMOJIS['inactive']} Before", f"`{before.nick or before.name}`", True),
                    (f"{EMOJIS['active']} After", f"`{after.nick or after.name}`", True),
                ],
                user_ids=[after.id],
                guild_id=guild_id,
                dangerous=False,
            )

        if before.roles != after.roles:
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
                    fields=[(f"{EMOJIS['yes']} Added Roles", ", ".join(r.mention for r in added), True)],
                    user_ids=[after.id],
                    guild_id=guild_id,
                    dangerous=elevated,
                )
            if removed:
                await self._dispatch_log(
                    "member_update",
                    "Member Role Remove",
                    f"Role(s) removed from {_format_user(after)}.",
                    fields=[(f"{EMOJIS['no']} Removed Roles", ", ".join(r.mention for r in removed), True)],
                    user_ids=[after.id],
                    guild_id=guild_id,
                    dangerous=False,
                )

        if before.timed_out_until != after.timed_out_until:
            actor = await self._fetch_audit_actor(
                after.guild, discord.AuditLogAction.member_update, target_id=after.id
            )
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
                    (f"{EMOJIS['punishment']} Timeout Until", until_txt, True),
                    (f"{EMOJIS['moderator']} Moderator (Audit)", _format_user(actor) if actor else "*Unknown*", True),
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
                (f"{EMOJIS['punishment']} Banned By (Audit)", _format_user(actor) if actor else "*Unknown*", True),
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
                (f"{EMOJIS['check']} Unbanned By (Audit)", _format_user(actor) if actor else "*Unknown*", True),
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
            fields=[(f"{EMOJIS['admin']} Created By", _format_user(actor) if actor else "*Unknown*", True)],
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
            fields=[(f"{EMOJIS['admin']} Deleted By", _format_user(actor) if actor else "*Unknown*", True)],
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
                (f"{EMOJIS['utility']} Changes", "\n".join(f"• {d}" for d in diffs), False),
                (f"{EMOJIS['admin']} Updated By", _format_user(actor) if actor else "*Unknown*", True),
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
            fields=[(f"{EMOJIS['server']} Created By", _format_user(actor) if actor else "*Unknown*", True)],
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
            fields=[(f"{EMOJIS['server']} Deleted By", _format_user(actor) if actor else "*Unknown*", True)],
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
                (f"{EMOJIS['utility']} Changes", "\n".join(f"• {d}" for d in diffs), False),
                (f"{EMOJIS['server']} Updated By", _format_user(actor) if actor else "*Unknown*", True),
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
            fields=[(f"{EMOJIS['utility']} Changes", "\n".join(f"• {d}" for d in diffs), False)],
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
                (f"{EMOJIS['yes']} Added", ", ".join(f"`{n}`" for n in added) if added else "*None*", True),
                (f"{EMOJIS['no']} Removed", ", ".join(f"`{n}`" for n in removed) if removed else "*None*", True),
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
                msg = f"{EMOJIS['active']} {_format_user(member)} joined voice channel {_format_channel(after.channel)}."
                title = "Voice Channel Join"
            elif before.channel is not None and after.channel is None:
                msg = f"{EMOJIS['inactive']} {_format_user(member)} left voice channel {_format_channel(before.channel)}."
                title = "Voice Channel Leave"
            else:
                msg = (
                    f"{EMOJIS['utility']} {_format_user(member)} moved from {_format_channel(before.channel)} "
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
                fields=[(f"{EMOJIS['utility']} Changes", "\n".join(f"• {f}" for f in flags), False)],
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
            fields=[(f"{EMOJIS['webhook']} Recent Actor (Audit)", _format_user(actor) if actor else "*Unknown*", True)],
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
                (f"{EMOJIS['utility']} Changes", "\n".join(f"• {d}" for d in diffs), False),
                (f"{EMOJIS['settings']} Updated By", _format_user(actor) if actor else "*Unknown*", True),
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
            f"{EMOJIS['yes']} Joined server **{guild.name}** (`{guild.id}`) with `{guild.member_count}` members.",
            user_ids=[guild.owner_id],
            guild_id=guild.id,
            dangerous=False,
        )

    @commands.Cog.listener()
    async def on_guild_remove(self, guild: discord.Guild):
        await self._dispatch_log(
            "guild",
            "Bot Removed From Guild",
            f"{EMOJIS['no']} Left or was removed from server **{guild.name}** (`{guild.id}`).",
            user_ids=[guild.owner_id],
            guild_id=guild.id,
            dangerous=True,
        )


async def setup(bot: commands.Bot):
    await bot.add_cog(Logs(bot))
