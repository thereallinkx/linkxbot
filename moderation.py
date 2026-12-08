import asyncio
import datetime
import re
import secrets
from collections import defaultdict, deque

import discord
from discord import app_commands
from discord.ext import commands, tasks


LOG_CH_ID = 1579874773197127801
CASE_RE = re.compile(r"Case\s*#(\d{15,21})", re.IGNORECASE)
Q_ROLE_NAME = "Quarantined"

C_MAIN = discord.Color.from_rgb(224, 36, 36)
C_WARN = discord.Color.from_rgb(241, 196, 15)
C_ERR = discord.Color.from_rgb(153, 27, 27)
C_OK = discord.Color.from_rgb(46, 204, 113)
C_INFO = discord.Color.from_rgb(52, 152, 219)


def _new_case_id() -> str:
    head = str(secrets.randbelow(9) + 1)
    tail = "".join(str(secrets.randbelow(10)) for _ in range(18))
    return head + tail


def _parse_time(raw: str | None) -> datetime.timedelta | None:
    if not raw:
        return None
    parts = re.findall(r"(\d+)\s*([smhdw])", raw.lower().strip())
    if not parts:
        return None
    mult = {"s": 1, "m": 60, "h": 3600, "d": 86400, "w": 604800}
    secs = sum(int(num) * mult[unit] for num, unit in parts)
    if secs <= 0:
        return None
    return datetime.timedelta(seconds=min(secs, 28 * 86400))


def _neat_embed(
    title: str,
    color: discord.Color = C_MAIN,
    fields: list[tuple[str, str, bool]] | None = None,
    description: str | None = None,
    case_id: str | None = None,
) -> discord.Embed:
    emb = discord.Embed(
        title=title,
        description=description,
        color=color,
        timestamp=discord.utils.utcnow(),
    )
    if fields:
        for name, val, inline in fields:
            emb.add_field(name=name, value=val[:1024], inline=inline)
    footer_txt = f"Case #{case_id} • Juniper Mod" if case_id else "Juniper Mod"
    emb.set_footer(text=footer_txt)
    return emb


class Moderation(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self._msg_hist: dict[tuple[int, int], deque[float]] = defaultdict(deque)
        self._mention_hist: dict[tuple[int, int], deque[float]] = defaultdict(deque)
        self._join_hist: dict[int, deque[float]] = defaultdict(deque)
        self._nuke_hist: dict[tuple[int, int], deque[float]] = defaultdict(deque)
        self._cfg: dict[int, dict[str, int | bool]] = defaultdict(
            lambda: {
                "antispam": True,
                "spam_max": 6,
                "spam_win": 7,
                "antimention": True,
                "mention_max": 6,
                "antiraid": True,
                "raid_max": 8,
                "raid_win": 15,
                "antinuke": True,
                "nuke_max": 3,
                "nuke_win": 20,
                "min_age_days": 3,
            }
        )
        self._sweep_task.start()

    def cog_unload(self):
        self._sweep_task.cancel()

    @tasks.loop(minutes=5)
    async def _sweep_task(self):
        now = discord.utils.utcnow().timestamp()
        for store in (self._msg_hist, self._mention_hist, self._nuke_hist):
            for k in list(store.keys()):
                dq = store[k]
                while dq and now - dq[0] > 60:
                    dq.popleft()
                if not dq:
                    del store[k]
        for gid in list(self._join_hist.keys()):
            dq = self._join_hist[gid]
            while dq and now - dq[0] > 60:
                dq.popleft()
            if not dq:
                del self._join_hist[gid]

    async def cog_command_error(self, ctx: commands.Context, error: commands.CommandError):
        if isinstance(error, commands.HybridCommandError):
            error = error.original  # type: ignore[assignment]

        if isinstance(error, commands.MissingPermissions):
            perms = ", ".join(p.replace("_", " ").title() for p in error.missing_permissions)
            await ctx.reply(
                embed=_neat_embed("[x] Missing Permissions", C_ERR, description=f"Required: `{perms}`"),
                ephemeral=True,
            )
        elif isinstance(error, commands.BotMissingPermissions):
            perms = ", ".join(p.replace("_", " ").title() for p in error.missing_permissions)
            await ctx.reply(
                embed=_neat_embed("[!] Bot Missing Permissions", C_WARN, description=f"Required: `{perms}`"),
                ephemeral=True,
            )
        elif isinstance(error, (commands.MemberNotFound, commands.UserNotFound)):
            await ctx.reply(
                embed=_neat_embed("[!] User Not Found", C_WARN, description="Mention a user or pass a valid numeric ID."),
                ephemeral=True,
            )
        elif isinstance(error, commands.ChannelNotFound):
            await ctx.reply(
                embed=_neat_embed("[!] Channel Not Found", C_WARN, description="Specify a valid text channel."),
                ephemeral=True,
            )
        elif isinstance(error, commands.MissingRequiredArgument):
            await ctx.reply(
                embed=_neat_embed("[!] Missing Argument", C_WARN, description=f"Missing `{error.param.name}`."),
                ephemeral=True,
            )
        elif isinstance(error, commands.BadArgument):
            await ctx.reply(
                embed=_neat_embed("[!] Invalid Argument", C_WARN, description=str(error)),
                ephemeral=True,
            )
        else:
            raise error

    async def _log_ch(self) -> discord.TextChannel | None:
        ch = self.bot.get_channel(LOG_CH_ID)
        if ch is None:
            try:
                ch = await self.bot.fetch_channel(LOG_CH_ID)
            except discord.HTTPException:
                return None
        return ch if isinstance(ch, discord.TextChannel) else None

    async def _write_case(
        self,
        guild: discord.Guild,
        action: str,
        target: discord.abc.Snowflake | str,
        mod: discord.abc.Snowflake | str,
        reason: str,
        color: discord.Color = C_MAIN,
        duration: str | None = None,
        extra: str | None = None,
        dm_user: discord.User | discord.Member | None = None,
    ) -> tuple[str, discord.Message | None]:
        cid = _new_case_id()
        clean_reason = (reason or "No reason provided").strip()

        if dm_user and not dm_user.bot:
            dm_fields = [("Server", guild.name, True), ("Case", f"`#{cid}`", True)]
            if duration:
                dm_fields.append(("Duration", f"`{duration}`", True))
            dm_fields.append(("Reason", clean_reason, False))
            try:
                await dm_user.send(embed=_neat_embed(f"Notice — {action}", color, dm_fields, case_id=cid))
            except discord.HTTPException:
                pass

        ch = await self._log_ch()
        if not ch:
            return cid, None

        t_str = f"{target.mention} (`{target}` / `{target.id}`)" if isinstance(target, (discord.Member, discord.User)) else str(target)
        m_str = f"{mod.mention} (`{mod}` / `{mod.id}`)" if isinstance(mod, (discord.Member, discord.User)) else str(mod)

        fields = [("Target", t_str, False), ("Moderator", m_str, False)]
        if duration:
            fields.append(("Duration", f"`{duration}`", True))
        fields.append(("Reason", clean_reason, False))
        if extra:
            fields.append(("Meta", extra, False))

        emb = _neat_embed(f"Case #{cid} • {action}", color, fields, case_id=cid)
        try:
            msg = await ch.send(embed=emb)
            return cid, msg
        except discord.HTTPException:
            return cid, None

    def _msg_case_id(self, msg: discord.Message) -> str | None:
        if msg.embeds:
            e = msg.embeds[0]
            if e.title:
                m = CASE_RE.search(e.title)
                if m:
                    return m.group(1)
            if e.footer and e.footer.text:
                m = CASE_RE.search(e.footer.text)
                if m:
                    return m.group(1)
        if msg.content:
            m = CASE_RE.search(msg.content)
            if m:
                return m.group(1)
        return None

    async def _find_case(self, ch: discord.TextChannel, case_id: str, limit: int = 1500) -> discord.Message | None:
        target_id = case_id.lstrip("#").strip()
        async for msg in ch.history(limit=limit):
            if self._msg_case_id(msg) == target_id:
                return msg
        return None

    async def _cases_for_user(self, ch: discord.TextChannel, user_id: int, limit: int = 1500) -> list[tuple[str, discord.Message]]:
        out: list[tuple[str, discord.Message]] = []
        uid_str = str(user_id)
        async for msg in ch.history(limit=limit):
            cid = self._msg_case_id(msg)
            if not cid or not msg.embeds:
                continue
            t_val = next((f.value for f in msg.embeds[0].fields if f.name == "Target"), "")
            if f"`{uid_str}`" in t_val or uid_str in t_val:
                out.append((cid, msg))
        return out

    def _check_perms_and_rank(self, actor: discord.Member, victim: discord.Member) -> str | None:
        if victim.id == actor.id:
            return "You cannot target yourself."
        if victim.id == actor.guild.owner_id:
            return "You cannot target the server owner."
        if actor.guild.me:
            if victim.id == actor.guild.me.id:
                return "I cannot target myself."
            if victim.top_role >= actor.guild.me.top_role:
                return "Target role is above or equal to my top role."
        if actor.id != actor.guild.owner_id and victim.top_role >= actor.top_role:
            return "Target role is above or equal to your top role."
        return None

    async def _quarantine_role(self, guild: discord.Guild) -> discord.Role:
        role = discord.utils.get(guild.roles, name=Q_ROLE_NAME)
        if role:
            return role
        role = await guild.create_role(name=Q_ROLE_NAME, color=C_ERR, reason="Quarantine role setup")
        for c in guild.channels:
            try:
                await c.set_permissions(
                    role,
                    view_channel=False,
                    send_messages=False,
                    speak=False,
                    connect=False,
                    add_reactions=False,
                )
            except discord.HTTPException:
                pass
        return role

    async def _reply_case(
        self,
        ctx: commands.Context,
        summary: str,
        cid: str,
        msg: discord.Message | None,
        color: discord.Color = C_MAIN,
    ):
        desc = f"{summary}\n**Case:** `#{cid}`"
        if msg:
            desc += f" • [Log Entry]({msg.jump_url})"
        await ctx.reply(embed=_neat_embed("[+] Action Logged", color, description=desc, case_id=cid), ephemeral=True)

    @commands.hybrid_command(name="warn", description="Warn a member and log a case.")
    @commands.guild_only()
    @commands.has_permissions(moderate_members=True)
    @app_commands.describe(member="Member to warn", reason="Reason")
    async def warn(self, ctx: commands.Context, member: discord.Member, *, reason: str = "No reason provided"):
        assert ctx.guild and isinstance(ctx.author, discord.Member)
        err = self._check_perms_and_rank(ctx.author, member)
        if err:
            await ctx.reply(embed=_neat_embed("[x] Denied", C_ERR, description=err), ephemeral=True)
            return
        await ctx.defer(ephemeral=True)
        cid, msg = await self._write_case(ctx.guild, "Warn", member, ctx.author, reason, C_WARN, dm_user=member)
        await self._reply_case(ctx, f"Warned {member.mention}.", cid, msg, C_WARN)

    @commands.hybrid_command(name="mute", description="Timeout a member for a set duration.")
    @commands.guild_only()
    @commands.has_permissions(moderate_members=True)
    @commands.bot_has_permissions(moderate_members=True)
    @app_commands.describe(member="Member to mute", duration="Duration (e.g. 10m, 2h, 1d)", reason="Reason")
    async def mute(self, ctx: commands.Context, member: discord.Member, duration: str = "10m", *, reason: str = "No reason provided"):
        assert ctx.guild and isinstance(ctx.author, discord.Member)
        err = self._check_perms_and_rank(ctx.author, member)
        if err:
            await ctx.reply(embed=_neat_embed("[x] Denied", C_ERR, description=err), ephemeral=True)
            return
        td = _parse_time(duration)
        if not td:
            await ctx.reply(embed=_neat_embed("[!] Bad Duration", C_WARN, description="Use `s`, `m`, `h`, `d`, or `w` (max `28d`)."), ephemeral=True)
            return
        await ctx.defer(ephemeral=True)
        until = discord.utils.utcnow() + td
        await member.timeout(until, reason=f"{reason} | By {ctx.author}")
        cid, msg = await self._write_case(
            ctx.guild,
            "Mute",
            member,
            ctx.author,
            reason,
            C_WARN,
            duration=duration,
            extra=f"Ends: <t:{int(until.timestamp())}:R>",
            dm_user=member,
        )
        await self._reply_case(ctx, f"Muted {member.mention} for `{duration}`.", cid, msg, C_WARN)

    @commands.hybrid_command(name="unmute", description="Remove timeout from a member.")
    @commands.guild_only()
    @commands.has_permissions(moderate_members=True)
    @commands.bot_has_permissions(moderate_members=True)
    @app_commands.describe(member="Member to unmute", reason="Reason")
    async def unmute(self, ctx: commands.Context, member: discord.Member, *, reason: str = "Timeout removed"):
        assert ctx.guild and isinstance(ctx.author, discord.Member)
        err = self._check_perms_and_rank(ctx.author, member)
        if err:
            await ctx.reply(embed=_neat_embed("[x] Denied", C_ERR, description=err), ephemeral=True)
            return
        await ctx.defer(ephemeral=True)
        await member.timeout(None, reason=f"{reason} | By {ctx.author}")
        cid, msg = await self._write_case(ctx.guild, "Unmute", member, ctx.author, reason, C_OK)
        await self._reply_case(ctx, f"Unmuted {member.mention}.", cid, msg, C_OK)

    @commands.hybrid_command(name="kick", description="Kick a member from the server.")
    @commands.guild_only()
    @commands.has_permissions(kick_members=True)
    @commands.bot_has_permissions(kick_members=True)
    @app_commands.describe(member="Member to kick", reason="Reason")
    async def kick(self, ctx: commands.Context, member: discord.Member, *, reason: str = "No reason provided"):
        assert ctx.guild and isinstance(ctx.author, discord.Member)
        err = self._check_perms_and_rank(ctx.author, member)
        if err:
            await ctx.reply(embed=_neat_embed("[x] Denied", C_ERR, description=err), ephemeral=True)
            return
        await ctx.defer(ephemeral=True)
        cid, msg = await self._write_case(ctx.guild, "Kick", member, ctx.author, reason, C_MAIN, dm_user=member)
        await member.kick(reason=f"[Case #{cid}] {reason} | By {ctx.author}")
        await self._reply_case(ctx, f"Kicked `{member}`.", cid, msg, C_MAIN)

    @commands.hybrid_command(name="ban", description="Ban a user from the server.")
    @commands.guild_only()
    @commands.has_permissions(ban_members=True)
    @commands.bot_has_permissions(ban_members=True)
    @app_commands.describe(user="User or ID to ban", delete_days="Message history days to wipe (0-7)", reason="Reason")
    async def ban(self, ctx: commands.Context, user: discord.User, delete_days: int = 1, *, reason: str = "No reason provided"):
        assert ctx.guild and isinstance(ctx.author, discord.Member)
        if not 0 <= delete_days <= 7:
            await ctx.reply(embed=_neat_embed("[!] Range Error", C_WARN, description="`delete_days` must be `0`–`7`."), ephemeral=True)
            return
        m = ctx.guild.get_member(user.id)
        if m:
            err = self._check_perms_and_rank(ctx.author, m)
            if err:
                await ctx.reply(embed=_neat_embed("[x] Denied", C_ERR, description=err), ephemeral=True)
                return
        await ctx.defer(ephemeral=True)
        cid, msg = await self._write_case(
            ctx.guild,
            "Ban",
            user,
            ctx.author,
            reason,
            C_ERR,
            extra=f"Purged messages: `{delete_days}d`",
            dm_user=m or user,
        )
        await ctx.guild.ban(user, delete_message_seconds=delete_days * 86400, reason=f"[Case #{cid}] {reason} | By {ctx.author}")
        await self._reply_case(ctx, f"Banned `{user}` (`{user.id}`).", cid, msg, C_ERR)

    @commands.hybrid_command(name="softban", description="Ban and immediately unban to clear recent messages.")
    @commands.guild_only()
    @commands.has_permissions(ban_members=True)
    @commands.bot_has_permissions(ban_members=True)
    @app_commands.describe(member="Member to softban", delete_days="Message history days to wipe (1-7)", reason="Reason")
    async def softban(self, ctx: commands.Context, member: discord.Member, delete_days: int = 1, *, reason: str = "No reason provided"):
        assert ctx.guild and isinstance(ctx.author, discord.Member)
        if not 1 <= delete_days <= 7:
            await ctx.reply(embed=_neat_embed("[!] Range Error", C_WARN, description="`delete_days` must be `1`–`7`."), ephemeral=True)
            return
        err = self._check_perms_and_rank(ctx.author, member)
        if err:
            await ctx.reply(embed=_neat_embed("[x] Denied", C_ERR, description=err), ephemeral=True)
            return
        await ctx.defer(ephemeral=True)
        cid, msg = await self._write_case(
            ctx.guild,
            "Softban",
            member,
            ctx.author,
            reason,
            C_MAIN,
            extra=f"Wiped `{delete_days}d` of messages & unbanned",
            dm_user=member,
        )
        await ctx.guild.ban(member, delete_message_seconds=delete_days * 86400, reason=f"[Case #{cid}] Softban: {reason}")
        await ctx.guild.unban(member, reason=f"[Case #{cid}] Softban lift")
        await self._reply_case(ctx, f"Softbanned `{member}`.", cid, msg, C_MAIN)

    @commands.hybrid_command(name="tempban", description="Ban a user for a set duration.")
    @commands.guild_only()
    @commands.has_permissions(ban_members=True)
    @commands.bot_has_permissions(ban_members=True)
    @app_commands.describe(user="User to tempban", duration="Duration (e.g. 1h, 1d, 7d)", delete_days="Days to wipe (0-7)", reason="Reason")
    async def tempban(self, ctx: commands.Context, user: discord.User, duration: str, delete_days: int = 1, *, reason: str = "No reason provided"):
        assert ctx.guild and isinstance(ctx.author, discord.Member)
        if not 0 <= delete_days <= 7:
            await ctx.reply(embed=_neat_embed("[!] Range Error", C_WARN, description="`delete_days` must be `0`–`7`."), ephemeral=True)
            return
        m = ctx.guild.get_member(user.id)
        if m:
            err = self._check_perms_and_rank(ctx.author, m)
            if err:
                await ctx.reply(embed=_neat_embed("[x] Denied", C_ERR, description=err), ephemeral=True)
                return
        td = _parse_time(duration)
        if not td:
            await ctx.reply(embed=_neat_embed("[!] Bad Duration", C_WARN, description="Use `s`, `m`, `h`, `d`, or `w` (max `28d`)."), ephemeral=True)
            return
        await ctx.defer(ephemeral=True)
        ends_at = discord.utils.utcnow() + td
        cid, msg = await self._write_case(
            ctx.guild,
            "Tempban",
            user,
            ctx.author,
            reason,
            C_ERR,
            duration=duration,
            extra=f"Unban: <t:{int(ends_at.timestamp())}:R>",
            dm_user=m or user,
        )
        await ctx.guild.ban(user, delete_message_seconds=delete_days * 86400, reason=f"[Case #{cid}] Tempban ({duration}): {reason}")

        guild = ctx.guild

        async def _lift_ban():
            await asyncio.sleep(td.total_seconds())
            try:
                await guild.unban(user, reason=f"[Case #{cid}] Tempban expired")
                await self._write_case(guild, "Auto-Unban", user, self.bot.user or "System", f"Tempban `{duration}` elapsed", C_OK, extra=f"Ref: `#{cid}`")
            except discord.HTTPException:
                pass

        self.bot.loop.create_task(_lift_ban())
        await self._reply_case(ctx, f"Tempbanned `{user}` for `{duration}`.", cid, msg, C_ERR)

    @commands.hybrid_command(name="unban", description="Unban a user by numeric ID.")
    @commands.guild_only()
    @commands.has_permissions(ban_members=True)
    @commands.bot_has_permissions(ban_members=True)
    @app_commands.describe(user_id="Numeric user ID", reason="Reason")
    async def unban(self, ctx: commands.Context, user_id: str, *, reason: str = "Ban lifted"):
        assert ctx.guild and isinstance(ctx.author, discord.Member)
        raw_id = user_id.strip("<@!>")
        if not raw_id.isdigit():
            await ctx.reply(embed=_neat_embed("[!] Invalid ID", C_WARN, description="Enter a numeric user ID."), ephemeral=True)
            return
        uid = int(raw_id)
        await ctx.defer(ephemeral=True)
        try:
            entry = await ctx.guild.fetch_ban(discord.Object(id=uid))
            await ctx.guild.unban(entry.user, reason=f"{reason} | By {ctx.author}")
            target_ref: discord.abc.Snowflake | str = entry.user
        except discord.NotFound:
            await ctx.reply(embed=_neat_embed("[!] Not Banned", C_WARN, description=f"No active ban for `{uid}`."), ephemeral=True)
            return
        cid, msg = await self._write_case(ctx.guild, "Unban", target_ref, ctx.author, reason, C_OK)
        await self._reply_case(ctx, f"Unbanned `{uid}`.", cid, msg, C_OK)

    @commands.hybrid_command(name="quarantine", description="Strip roles and quarantine a member.")
    @commands.guild_only()
    @commands.has_permissions(moderate_members=True, manage_roles=True)
    @commands.bot_has_permissions(manage_roles=True, manage_channels=True)
    @app_commands.describe(member="Member to quarantine", reason="Reason")
    async def quarantine(self, ctx: commands.Context, member: discord.Member, *, reason: str = "Quarantined"):
        assert ctx.guild and isinstance(ctx.author, discord.Member)
        err = self._check_perms_and_rank(ctx.author, member)
        if err:
            await ctx.reply(embed=_neat_embed("[x] Denied", C_ERR, description=err), ephemeral=True)
            return
        await ctx.defer(ephemeral=True)
        qrole = await self._quarantine_role(ctx.guild)
        stripped = [
            r
            for r in member.roles
            if r != ctx.guild.default_role and not r.managed and ctx.guild.me and r < ctx.guild.me.top_role
        ]
        ids_csv = ",".join(str(r.id) for r in stripped) or "none"
        if stripped:
            await member.remove_roles(*stripped, reason=f"Quarantine: {reason}")
        await member.add_roles(qrole, reason=f"Quarantine: {reason}")
        cid, msg = await self._write_case(ctx.guild, "Quarantine", member, ctx.author, reason, C_ERR, extra=f"SavedRoles:[{ids_csv}]")
        await self._reply_case(ctx, f"Quarantined {member.mention}.", cid, msg, C_ERR)

    @commands.hybrid_command(name="unquarantine", description="Remove quarantine and restore roles from log cache.")
    @commands.guild_only()
    @commands.has_permissions(moderate_members=True, manage_roles=True)
    @commands.bot_has_permissions(manage_roles=True)
    @app_commands.describe(member="Member to release", reason="Reason")
    async def unquarantine(self, ctx: commands.Context, member: discord.Member, *, reason: str = "Released"):
        assert ctx.guild and isinstance(ctx.author, discord.Member)
        err = self._check_perms_and_rank(ctx.author, member)
        if err:
            await ctx.reply(embed=_neat_embed("[x] Denied", C_ERR, description=err), ephemeral=True)
            return
        await ctx.defer(ephemeral=True)
        qrole = discord.utils.get(ctx.guild.roles, name=Q_ROLE_NAME)
        if qrole and qrole in member.roles:
            await member.remove_roles(qrole, reason=reason)

        restored: list[str] = []
        ch = await self._log_ch()
        if ch:
            for _, msg in await self._cases_for_user(ch, member.id, limit=500):
                if not msg.embeds:
                    continue
                title = (msg.embeds[0].title or "").upper()
                if "QUARANTINE" in title and "UNQUARANTINE" not in title:
                    meta = next((f.value for f in msg.embeds[0].fields if f.name == "Meta"), "")
                    m = re.search(r"SavedRoles:\[([^\]]*)\]", meta)
                    if m and m.group(1) != "none":
                        roles = [
                            r
                            for rid in m.group(1).split(",")
                            if rid.strip().isdigit()
                            and (r := ctx.guild.get_role(int(rid))) is not None
                            and not r.managed
                            and ctx.guild.me
                            and r < ctx.guild.me.top_role
                        ]
                        if roles:
                            await member.add_roles(*roles, reason=reason)
                            restored = [r.name for r in roles]
                    break

        cid, msg = await self._write_case(
            ctx.guild,
            "Unquarantine",
            member,
            ctx.author,
            reason,
            C_OK,
            extra=f"Restored: {', '.join(restored) or 'none'}",
        )
        await self._reply_case(ctx, f"Unquarantined {member.mention}.", cid, msg, C_OK)

    @commands.hybrid_command(name="lock", description="Lock a text channel for @everyone.")
    @commands.guild_only()
    @commands.has_permissions(manage_channels=True)
    @commands.bot_has_permissions(manage_channels=True)
    @app_commands.describe(channel="Channel to lock", reason="Reason")
    async def lock(self, ctx: commands.Context, channel: discord.TextChannel | None = None, *, reason: str = "Channel locked"):
        assert ctx.guild and isinstance(ctx.author, discord.Member)
        ch = channel or (ctx.channel if isinstance(ctx.channel, discord.TextChannel) else None)
        if not ch:
            await ctx.reply(embed=_neat_embed("[!] Channel Required", C_WARN, description="Run in a text channel or pass one."), ephemeral=True)
            return
        await ctx.defer(ephemeral=True)
        ow = ch.overwrites_for(ctx.guild.default_role)
        ow.send_messages = False
        await ch.set_permissions(ctx.guild.default_role, overwrite=ow, reason=f"{reason} | By {ctx.author}")
        cid, msg = await self._write_case(ctx.guild, "Lock", ch.mention, ctx.author, reason, C_INFO)
        await ch.send(embed=_neat_embed("[#] Channel Locked", C_MAIN, description=reason, case_id=cid))
        await self._reply_case(ctx, f"Locked {ch.mention}.", cid, msg, C_INFO)

    @commands.hybrid_command(name="unlock", description="Unlock a locked text channel.")
    @commands.guild_only()
    @commands.has_permissions(manage_channels=True)
    @commands.bot_has_permissions(manage_channels=True)
    @app_commands.describe(channel="Channel to unlock", reason="Reason")
    async def unlock(self, ctx: commands.Context, channel: discord.TextChannel | None = None, *, reason: str = "Channel unlocked"):
        assert ctx.guild and isinstance(ctx.author, discord.Member)
        ch = channel or (ctx.channel if isinstance(ctx.channel, discord.TextChannel) else None)
        if not ch:
            await ctx.reply(embed=_neat_embed("[!] Channel Required", C_WARN, description="Run in a text channel or pass one."), ephemeral=True)
            return
        await ctx.defer(ephemeral=True)
        ow = ch.overwrites_for(ctx.guild.default_role)
        ow.send_messages = None
        await ch.set_permissions(ctx.guild.default_role, overwrite=ow, reason=f"{reason} | By {ctx.author}")
        cid, msg = await self._write_case(ctx.guild, "Unlock", ch.mention, ctx.author, reason, C_OK)
        await ch.send(embed=_neat_embed("[+] Channel Unlocked", C_OK, description=reason, case_id=cid))
        await self._reply_case(ctx, f"Unlocked {ch.mention}.", cid, msg, C_OK)

    @commands.hybrid_command(name="slowmode", description="Set channel slowmode (0-21600s).")
    @commands.guild_only()
    @commands.has_permissions(manage_channels=True)
    @commands.bot_has_permissions(manage_channels=True)
    @app_commands.describe(seconds="Delay in seconds (0 to clear)", channel="Target channel", reason="Reason")
    async def slowmode(self, ctx: commands.Context, seconds: int, channel: discord.TextChannel | None = None, *, reason: str = "Slowmode updated"):
        assert ctx.guild and isinstance(ctx.author, discord.Member)
        if not 0 <= seconds <= 21600:
            await ctx.reply(embed=_neat_embed("[!] Range Error", C_WARN, description="Use `0`–`21600` seconds."), ephemeral=True)
            return
        ch = channel or (ctx.channel if isinstance(ctx.channel, discord.TextChannel) else None)
        if not ch:
            await ctx.reply(embed=_neat_embed("[!] Channel Required", C_WARN, description="Run in a text channel or pass one."), ephemeral=True)
            return
        await ctx.defer(ephemeral=True)
        await ch.edit(slowmode_delay=seconds, reason=f"{reason} | By {ctx.author}")
        cid, msg = await self._write_case(ctx.guild, "Slowmode", ch.mention, ctx.author, reason, C_INFO, duration=f"{seconds}s")
        await self._reply_case(ctx, f"Slowmode in {ch.mention} set to `{seconds}s`.", cid, msg, C_INFO)

    @commands.hybrid_command(name="purge", description="Delete recent messages (1-100).")
    @commands.guild_only()
    @commands.has_permissions(manage_messages=True)
    @commands.bot_has_permissions(manage_messages=True, read_message_history=True)
    @app_commands.describe(amount="Number of messages (1-100)", member="Filter to member", reason="Reason")
    async def purge(self, ctx: commands.Context, amount: int, member: discord.Member | None = None, *, reason: str = "Bulk purge"):
        assert ctx.guild and isinstance(ctx.author, discord.Member)
        if not 1 <= amount <= 100:
            await ctx.reply(embed=_neat_embed("[!] Range Error", C_WARN, description="Amount must be `1`–`100`."), ephemeral=True)
            return
        if not isinstance(ctx.channel, discord.TextChannel) or ctx.channel.id == LOG_CH_ID:
            await ctx.reply(embed=_neat_embed("[x] Blocked", C_ERR, description="Cannot purge this channel."), ephemeral=True)
            return
        await ctx.defer(ephemeral=True)
        if ctx.message:
            try:
                await ctx.message.delete()
            except discord.HTTPException:
                pass
        pred = (lambda m: m.author.id == member.id) if member else None
        deleted = await ctx.channel.purge(limit=amount, check=pred)
        cid, msg = await self._write_case(
            ctx.guild,
            "Purge",
            member or ctx.channel.mention,
            ctx.author,
            reason,
            C_INFO,
            extra=f"Removed `{len(deleted)}` message(s) in {ctx.channel.mention}",
        )
        await ctx.send(embed=_neat_embed("[~] Messages Purged", C_INFO, description=f"Deleted `{len(deleted)}` message(s).", case_id=cid), delete_after=6)
        if msg:
            await ctx.reply(embed=_neat_embed("[+] Action Logged", C_INFO, description=f"[Log Entry]({msg.jump_url})", case_id=cid), ephemeral=True)

    @commands.hybrid_command(name="nuke", description="Recreate a channel to wipe all messages.")
    @commands.guild_only()
    @commands.has_permissions(administrator=True)
    @commands.bot_has_permissions(manage_channels=True)
    @app_commands.describe(channel="Channel to nuke", reason="Reason")
    async def nuke(self, ctx: commands.Context, channel: discord.TextChannel | None = None, *, reason: str = "Channel nuked"):
        assert ctx.guild and isinstance(ctx.author, discord.Member)
        ch = channel or (ctx.channel if isinstance(ctx.channel, discord.TextChannel) else None)
        if not ch or ch.id == LOG_CH_ID:
            await ctx.reply(embed=_neat_embed("[x] Blocked", C_ERR, description="Invalid or protected channel."), ephemeral=True)
            return
        await ctx.defer(ephemeral=True)
        cloned = await ch.clone(reason=f"Nuke: {reason} | By {ctx.author}")
        await cloned.edit(position=ch.position)
        await ch.delete(reason=f"Nuke: {reason} | By {ctx.author}")
        cid, msg = await self._write_case(ctx.guild, "Nuke", f"#{cloned.name} (`{cloned.id}`)", ctx.author, reason, C_ERR)
        await cloned.send(embed=_neat_embed("[!] Channel Nuked", C_ERR, description=reason, case_id=cid))
        if cloned.id != ctx.channel.id:
            await self._reply_case(ctx, f"Nuked {cloned.mention}.", cid, msg, C_ERR)

    @commands.hybrid_command(name="case", description="Fetch a case from log channel 1579874773197127801.")
    @commands.guild_only()
    @commands.has_permissions(moderate_members=True)
    @app_commands.describe(case_id="Case ID")
    async def case(self, ctx: commands.Context, case_id: str):
        ch = await self._log_ch()
        if not ch:
            await ctx.reply(embed=_neat_embed("[x] Log Unavailable", C_ERR, description=f"Cannot access `{LOG_CH_ID}`."), ephemeral=True)
            return
        await ctx.defer(ephemeral=True)
        msg = await self._find_case(ch, case_id)
        if not msg or not msg.embeds:
            await ctx.reply(embed=_neat_embed("[!] Not Found", C_WARN, description=f"Case `#{case_id.lstrip('#')}` not found."), ephemeral=True)
            return
        emb = msg.embeds[0].copy()
        emb.add_field(name="Source", value=f"[Jump]({msg.jump_url})", inline=False)
        await ctx.reply(embed=emb, ephemeral=True)

    @commands.hybrid_command(name="reason", description="Update the reason on an existing case.")
    @commands.guild_only()
    @commands.has_permissions(moderate_members=True)
    @app_commands.describe(case_id="Case ID", new_reason="Updated reason")
    async def reason(self, ctx: commands.Context, case_id: str, *, new_reason: str):
        assert isinstance(ctx.author, discord.Member)
        ch = await self._log_ch()
        if not ch:
            await ctx.reply(embed=_neat_embed("[x] Log Unavailable", C_ERR, description=f"Cannot access `{LOG_CH_ID}`."), ephemeral=True)
            return
        await ctx.defer(ephemeral=True)
        msg = await self._find_case(ch, case_id)
        if not msg or not msg.embeds:
            await ctx.reply(embed=_neat_embed("[!] Not Found", C_WARN, description=f"Case `#{case_id.lstrip('#')}` not found."), ephemeral=True)
            return
        emb = msg.embeds[0].copy()
        for idx, f in enumerate(emb.fields):
            if f.name == "Reason":
                emb.set_field_at(idx, name="Reason", value=new_reason[:1024], inline=False)
                break
        emb.add_field(name="Updated By", value=f"{ctx.author.mention} • <t:{int(discord.utils.utcnow().timestamp())}:R>", inline=False)
        await msg.edit(embed=emb)
        await ctx.reply(embed=_neat_embed("[+] Reason Updated", C_OK, description=f"Updated `#{case_id.lstrip('#')}`.", case_id=case_id.lstrip("#")), ephemeral=True)

    @commands.hybrid_command(name="delcase", description="Delete a case from the log channel.")
    @commands.guild_only()
    @commands.has_permissions(administrator=True)
    @app_commands.describe(case_id="Case ID", reason="Reason")
    async def delcase(self, ctx: commands.Context, case_id: str, *, reason: str = "Case removed"):
        assert ctx.guild and isinstance(ctx.author, discord.Member)
        ch = await self._log_ch()
        if not ch:
            await ctx.reply(embed=_neat_embed("[x] Log Unavailable", C_ERR, description=f"Cannot access `{LOG_CH_ID}`."), ephemeral=True)
            return
        await ctx.defer(ephemeral=True)
        msg = await self._find_case(ch, case_id)
        if not msg:
            await ctx.reply(embed=_neat_embed("[!] Not Found", C_WARN, description=f"Case `#{case_id.lstrip('#')}` not found."), ephemeral=True)
            return
        clean = case_id.lstrip("#").strip()
        await msg.delete()
        await self._write_case(ctx.guild, "Case Deleted", f"Case `#{clean}`", ctx.author, reason, C_INFO)
        await ctx.reply(embed=_neat_embed("[~] Case Deleted", C_INFO, description=f"Removed `#{clean}`.", case_id=clean), ephemeral=True)

    @commands.hybrid_command(name="history", description="Show cases for a user from the log channel.")
    @commands.guild_only()
    @commands.has_permissions(moderate_members=True)
    @app_commands.describe(user="User or ID")
    async def history(self, ctx: commands.Context, user: discord.User):
        ch = await self._log_ch()
        if not ch:
            await ctx.reply(embed=_neat_embed("[x] Log Unavailable", C_ERR, description=f"Cannot access `{LOG_CH_ID}`."), ephemeral=True)
            return
        await ctx.defer(ephemeral=True)
        rows = await self._cases_for_user(ch, user.id, limit=1500)
        if not rows:
            await ctx.reply(embed=_neat_embed(f"History • {user}", C_INFO, description=f"No cases found for `{user}` (`{user.id}`)."), ephemeral=True)
            return
        fields: list[tuple[str, str, bool]] = []
        for cid, msg in rows[:15]:
            hdr = msg.embeds[0].title if msg.embeds and msg.embeds[0].title else f"Case #{cid}"
            rsn = next((f.value for f in msg.embeds[0].fields if f.name == "Reason"), "No reason") if msg.embeds else "No reason"
            fields.append((hdr, f"{rsn[:100]} • [Jump]({msg.jump_url})", False))
        await ctx.reply(
            embed=_neat_embed(f"History • {user}", C_MAIN, fields, description=f"Matched `{len(rows)}` case(s) for `{user.id}`."),
            ephemeral=True,
        )

    @commands.hybrid_command(name="clearhistory", description="Delete all cases for a user from the log channel.")
    @commands.guild_only()
    @commands.has_permissions(administrator=True)
    @app_commands.describe(user="User or ID", reason="Reason")
    async def clearhistory(self, ctx: commands.Context, user: discord.User, *, reason: str = "History cleared"):
        assert ctx.guild and isinstance(ctx.author, discord.Member)
        ch = await self._log_ch()
        if not ch:
            await ctx.reply(embed=_neat_embed("[x] Log Unavailable", C_ERR, description=f"Cannot access `{LOG_CH_ID}`."), ephemeral=True)
            return
        await ctx.defer(ephemeral=True)
        rows = await self._cases_for_user(ch, user.id, limit=1500)
        count = 0
        for _, msg in rows:
            try:
                await msg.delete()
                count += 1
            except discord.HTTPException:
                pass
        cid, _ = await self._write_case(ctx.guild, "History Cleared", user, ctx.author, reason, C_INFO, extra=f"Deleted `{count}` entry(s)")
        await ctx.reply(embed=_neat_embed("[~] History Cleared", C_INFO, description=f"Deleted `{count}` case(s) for `{user}`.", case_id=cid), ephemeral=True)

    @commands.hybrid_command(name="automod", description="Configure spam, mention, raid, nuke, and age guards.")
    @commands.guild_only()
    @commands.has_permissions(administrator=True)
    @app_commands.describe(
        antispam="Toggle anti-spam",
        antimention="Toggle mass-mention guard",
        antiraid="Toggle anti-raid",
        antinuke="Toggle anti-nuke",
        min_age_days="Minimum account age in days (0 disables)",
    )
    async def automod(
        self,
        ctx: commands.Context,
        antispam: bool | None = None,
        antimention: bool | None = None,
        antiraid: bool | None = None,
        antinuke: bool | None = None,
        min_age_days: int | None = None,
    ):
        assert ctx.guild
        cfg = self._cfg[ctx.guild.id]
        if antispam is not None:
            cfg["antispam"] = antispam
        if antimention is not None:
            cfg["antimention"] = antimention
        if antiraid is not None:
            cfg["antiraid"] = antiraid
        if antinuke is not None:
            cfg["antinuke"] = antinuke
        if min_age_days is not None and 0 <= min_age_days <= 365:
            cfg["min_age_days"] = min_age_days

        lines = "\n".join(f"`{k}`: **{v}**" for k, v in cfg.items())
        await ctx.reply(embed=_neat_embed("[+] Guard Config", C_MAIN, description=lines), ephemeral=True)

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        if not message.guild or message.author.bot or not isinstance(message.author, discord.Member):
            return
        if message.author.guild_permissions.moderate_members:
            return

        cfg = self._cfg[message.guild.id]
        now = discord.utils.utcnow().timestamp()

        if cfg["antispam"]:
            key = (message.guild.id, message.author.id)
            dq = self._msg_hist[key]
            dq.append(now)
            win = int(cfg["spam_win"])
            while dq and now - dq[0] > win:
                dq.popleft()
            if len(dq) >= int(cfg["spam_max"]):
                dq.clear()
                try:
                    await message.author.timeout(discord.utils.utcnow() + datetime.timedelta(minutes=10), reason="AutoMod: Spam")
                    await self._write_case(
                        message.guild,
                        "Auto-Mute",
                        message.author,
                        self.bot.user or "AutoMod",
                        f"{cfg['spam_max']}+ messages in {win}s",
                        C_WARN,
                        duration="10m",
                        extra=f"Channel: {message.channel.mention}",
                    )
                except discord.HTTPException:
                    pass
                return

        if cfg["antimention"]:
            total_mentions = len(message.mentions) + len(message.role_mentions)
            if total_mentions >= int(cfg["mention_max"]):
                try:
                    await message.delete()
                    await message.author.timeout(discord.utils.utcnow() + datetime.timedelta(minutes=15), reason="AutoMod: Mass mention")
                    await self._write_case(
                        message.guild,
                        "Auto-Mute",
                        message.author,
                        self.bot.user or "AutoMod",
                        f"{total_mentions} mentions in one message",
                        C_ERR,
                        duration="15m",
                        extra=f"Channel: {message.channel.mention}",
                    )
                except discord.HTTPException:
                    pass

    @commands.Cog.listener()
    async def on_member_join(self, member: discord.Member):
        if member.bot:
            return
        guild = member.guild
        cfg = self._cfg[guild.id]
        now = discord.utils.utcnow().timestamp()

        min_days = int(cfg["min_age_days"])
        if min_days > 0:
            age = (discord.utils.utcnow() - member.created_at).days
            if age < min_days:
                try:
                    await member.kick(reason=f"AutoMod: Account age {age}d < {min_days}d")
                    await self._write_case(guild, "Auto-Kick", member, self.bot.user or "AutoMod", f"Account age `{age}d` below `{min_days}d`", C_MAIN)
                    return
                except discord.HTTPException:
                    pass

        if cfg["antiraid"]:
            dq = self._join_hist[guild.id]
            dq.append(now)
            win = int(cfg["raid_win"])
            while dq and now - dq[0] > win:
                dq.popleft()
            if len(dq) >= int(cfg["raid_max"]):
                dq.clear()
                try:
                    await member.kick(reason="AutoMod: Join raid spike")
                    await self._write_case(guild, "Raid Kick", member, self.bot.user or "AutoMod", f"{cfg['raid_max']}+ joins in {win}s", C_ERR)
                except discord.HTTPException:
                    pass

    async def _track_destructive(self, guild: discord.Guild, kind: str, label: str):
        cfg = self._cfg[guild.id]
        if not cfg["antinuke"]:
            return
        now = discord.utils.utcnow().timestamp()
        actor: discord.Member | None = None
        try:
            async for entry in guild.audit_logs(limit=5):
                if entry.user and entry.user.id != (self.bot.user.id if self.bot.user else 0):
                    actor = guild.get_member(entry.user.id)
                    break
        except discord.Forbidden:
            pass

        aid = actor.id if actor else 0
        key = (guild.id, aid)
        dq = self._nuke_hist[key]
        dq.append(now)
        win = int(cfg["nuke_win"])
        while dq and now - dq[0] > win:
            dq.popleft()

        if len(dq) >= int(cfg["nuke_max"]) and actor and actor.id != guild.owner_id:
            dq.clear()
            if guild.me and actor.top_role < guild.me.top_role:
                try:
                    roles = [r for r in actor.roles if r != guild.default_role and not r.managed and r < guild.me.top_role]
                    if roles:
                        await actor.remove_roles(*roles, reason="Anti-Nuke: Role strip")
                    await self._write_case(
                        guild,
                        "Anti-Nuke",
                        actor,
                        self.bot.user or "Anti-Nuke",
                        f"{cfg['nuke_max']}+ {kind} ({label}) in {win}s",
                        C_ERR,
                    )
                except discord.HTTPException:
                    pass

    @commands.Cog.listener()
    async def on_guild_channel_delete(self, channel: discord.abc.GuildChannel):
        await self._track_destructive(channel.guild, "channel deletes", f"#{channel.name}")

    @commands.Cog.listener()
    async def on_guild_role_delete(self, role: discord.Role):
        await self._track_destructive(role.guild, "role deletes", f"@{role.name}")


async def setup(bot: commands.Bot):
    await bot.add_cog(Moderation(bot))
