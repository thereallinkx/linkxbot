from __future__ import annotations

import datetime
import re
from typing import Literal

import discord
from discord import app_commands
from discord.ext import commands

# Imported from main.py with safe fallbacks so standalone syntax checks still pass
try:
    from main import ERROR_DARK, JUNIPER_RED, OWNER_ID, WARN_AMBER, make_feedback_embed
except ImportError:  # pragma: no cover
    OWNER_ID = 1192929013669298319
    JUNIPER_RED = discord.Color.from_rgb(224, 36, 36)
    WARN_AMBER = discord.Color.from_rgb(241, 196, 15)
    ERROR_DARK = discord.Color.from_rgb(153, 27, 27)

    def make_feedback_embed(
        title: str, description: str, color: discord.Color = JUNIPER_RED
    ) -> discord.Embed:
        embed = discord.Embed(title=title, description=description, color=color)
        embed.set_footer(text="Juniper Control System")
        return embed


MODLOG_CHANNEL_ID = 1579874773197127801
STAFF_FORUM_CHANNEL_ID = 1579904543905284196
STAFF_THREAD_ID = 1579906177527980124

ActionType = Literal["WARN", "MUTE", "KICK", "BAN", "SOFTBAN"]

ACTION_COLORS: dict[str, discord.Color] = {
    "WARN": WARN_AMBER,
    "MUTE": WARN_AMBER,
    "KICK": JUNIPER_RED,
    "BAN": ERROR_DARK,
    "SOFTBAN": JUNIPER_RED,
}

CASE_TITLE_RE = re.compile(r"^\[(?:VOIDED\s*-\s*)?CASE\s*#(\d+)\]\s*\|\s*([A-Z]+)$")
USER_ID_RE = re.compile(r"\((\d{15,21})\)")
DURATION_RE = re.compile(r"^\s*(\d+)\s*([smhdw])\s*$", re.IGNORECASE)
SNOWFLAKE_RE = re.compile(r"(\d{15,21})")


def _parse_user_id(raw: str | int) -> int | None:
    if isinstance(raw, int):
        return raw if raw > 0 else None
    match = SNOWFLAKE_RE.search(raw.strip())
    return int(match.group(1)) if match else None


def _parse_duration(raw: str | None) -> datetime.timedelta | None:
    """Parse durations like 10m, 2h, 7d, 1w. Discord timeout max is 28 days."""
    if not raw:
        return None
    match = DURATION_RE.match(raw)
    if not match:
        raise ValueError("Use a duration such as `10m`, `2h`, `7d`, or `1w` (max `28d`).")

    amount = int(match.group(1))
    unit = match.group(2).lower()
    multipliers = {
        "s": 1,
        "m": 60,
        "h": 3600,
        "d": 86400,
        "w": 604800,
    }
    delta = datetime.timedelta(seconds=amount * multipliers[unit])
    if delta.total_seconds() <= 0 or delta > datetime.timedelta(days=28):
        raise ValueError("Mute duration must be greater than `0s` and at most `28d`.")
    return delta


def _extract_case_number(embed: discord.Embed) -> int | None:
    if not embed.title:
        return None
    match = CASE_TITLE_RE.match(embed.title.strip())
    if not match:
        return None
    return int(match.group(1))


def _extract_action(embed: discord.Embed) -> str:
    if not embed.title:
        return "UNKNOWN"
    match = CASE_TITLE_RE.match(embed.title.strip())
    return match.group(2) if match else "UNKNOWN"


def _is_voided(embed: discord.Embed) -> bool:
    if embed.title and embed.title.strip().startswith("[VOIDED"):
        return True
    for field in embed.fields:
        if field.name.strip().lower() == "status" and "voided" in field.value.lower():
            return True
    return False


def _extract_target_id(embed: discord.Embed) -> int | None:
    for field in embed.fields:
        if field.name.strip().lower() == "target":
            match = USER_ID_RE.search(field.value)
            if match:
                return int(match.group(1))
    return None


def _get_field_value(embed: discord.Embed, field_name: str) -> str:
    target = field_name.strip().lower()
    for field in embed.fields:
        if field.name.strip().lower() == target:
            return field.value
    return "N/A"


def _set_field_value(embed: discord.Embed, field_name: str, new_value: str) -> bool:
    target = field_name.strip().lower()
    for idx, field in enumerate(embed.fields):
        if field.name.strip().lower() == target:
            embed.set_field_at(
                idx,
                name=field.name,
                value=new_value,
                inline=field.inline,
            )
            return True
    embed.add_field(name=field_name, value=new_value, inline=False)
    return True


def _parse_staff_lists(content: str) -> tuple[list[int], list[int]]:
    """Parse High Admins and Moderators IDs from the staff thread message."""
    high_admins: list[int] = []
    moderators: list[int] = []
    section: str | None = None

    for raw_line in content.splitlines():
        line = raw_line.strip()
        lower = line.lower().rstrip(":")
        if lower in {"high admins", "high admin"}:
            section = "high_admins"
            continue
        if lower in {"moderators", "moderator", "mods", "mod"}:
            section = "moderators"
            continue

        ids_in_line = [int(m) for m in SNOWFLAKE_RE.findall(line)]
        if not ids_in_line or section is None:
            continue

        bucket = high_admins if section == "high_admins" else moderators
        for uid in ids_in_line:
            if uid not in bucket:
                bucket.append(uid)

    return high_admins, moderators


def _format_staff_lists(high_admins: list[int], moderators: list[int]) -> str:
    ha_lines = "\n".join(str(uid) for uid in high_admins) if high_admins else "None"
    mod_lines = "\n".join(str(uid) for uid in moderators) if moderators else "None"
    return f"High Admins:\n{ha_lines}\nModerators:\n{mod_lines}"


def _build_case_embed(
    *,
    case_number: int,
    action: ActionType,
    target: discord.abc.User,
    moderator: discord.abc.User,
    reason: str,
    guild: discord.Guild | None = None,
    duration_text: str | None = None,
    voided: bool = False,
    void_reason: str | None = None,
) -> discord.Embed:
    title_prefix = f"[VOIDED - CASE #{case_number}]" if voided else f"[CASE #{case_number}]"
    color = ERROR_DARK if voided else ACTION_COLORS.get(action, JUNIPER_RED)

    embed = discord.Embed(
        title=f"{title_prefix} | {action}",
        color=color,
        timestamp=discord.utils.utcnow(),
    )
    embed.add_field(
        name="Target",
        value=f"{target} (`{target.id}`)",
        inline=True,
    )
    embed.add_field(
        name="Moderator",
        value=f"{moderator} (`{moderator.id}`)",
        inline=True,
    )
    embed.add_field(
        name="Status",
        value="`VOIDED`" if voided else "`ACTIVE`",
        inline=True,
    )

    if duration_text:
        embed.add_field(name="Duration", value=f"`{duration_text}`", inline=True)

    if guild:
        embed.add_field(
            name="Server",
            value=f"{guild.name} (`{guild.id}`)",
            inline=True,
        )

    embed.add_field(
        name="Reason",
        value=reason.strip() if reason.strip() else "*No reason provided*",
        inline=False,
    )

    if voided:
        embed.add_field(
            name="Void Note",
            value=void_reason.strip() if void_reason and void_reason.strip() else "*Voided by moderator*",
            inline=False,
        )

    if hasattr(target, "display_avatar") and target.display_avatar:
        embed.set_thumbnail(url=target.display_avatar.url)

    embed.set_footer(text=f"Juniper Modlogs • Case #{case_number}")
    return embed


class PanelActionModal(discord.ui.Modal):
    """Modal collecting reason (and optional duration for mutes) from the user panel."""

    def __init__(
        self,
        panel_view: UserModPanelView,
        action: Literal["WARN", "MUTE", "KICK", "BAN"],
    ):
        super().__init__(title=f"{action} Action — Target {panel_view.target_id}")
        self.panel_view = panel_view
        self.action = action

        self.reason_input = discord.ui.TextInput(
            label="Reason",
            placeholder="Enter moderation reason...",
            style=discord.TextStyle.paragraph,
            required=False,
            max_length=500,
        )
        self.add_item(self.reason_input)

        self.duration_input: discord.ui.TextInput | None = None
        if action == "MUTE":
            self.duration_input = discord.ui.TextInput(
                label="Duration (e.g. 10m, 2h, 7d, 1w)",
                placeholder="10m",
                required=True,
                max_length=20,
            )
            self.add_item(self.duration_input)

    async def on_submit(self, interaction: discord.Interaction):
        reason = (self.reason_input.value or "").strip() or "No reason provided"
        duration_raw = (self.duration_input.value if self.duration_input else "10m").strip() or "10m"
        await self.panel_view.execute_panel_action(
            interaction=interaction,
            action=self.action,
            reason=reason,
            duration_raw=duration_raw,
        )


class UserModPanelView(discord.ui.View):
    """Interactive moderation panel for a target user ID showing logs and allowed actions."""

    def __init__(
        self,
        cog: Moderation,
        guild: discord.Guild | None,
        requester_id: int,
        target_id: int,
        can_high_mod: bool,
    ):
        super().__init__(timeout=240)
        self.cog = cog
        self.guild = guild
        self.requester_id = requester_id
        self.target_id = target_id
        self.can_high_mod = can_high_mod
        self._build_buttons()

    def _build_buttons(self):
        self.clear_items()

        warn_btn = discord.ui.Button(
            label="Warn",
            style=discord.ButtonStyle.secondary,
            row=0,
        )
        warn_btn.callback = self._on_warn
        self.add_item(warn_btn)

        mute_btn = discord.ui.Button(
            label="Mute",
            style=discord.ButtonStyle.secondary,
            disabled=self.guild is None,
            row=0,
        )
        mute_btn.callback = self._on_mute
        self.add_item(mute_btn)

        kick_btn = discord.ui.Button(
            label="Kick",
            style=discord.ButtonStyle.danger,
            disabled=(not self.can_high_mod) or (self.guild is None),
            row=0,
        )
        kick_btn.callback = self._on_kick
        self.add_item(kick_btn)

        ban_btn = discord.ui.Button(
            label="Ban",
            style=discord.ButtonStyle.danger,
            disabled=(not self.can_high_mod) or (self.guild is None),
            row=0,
        )
        ban_btn.callback = self._on_ban
        self.add_item(ban_btn)

        refresh_btn = discord.ui.Button(
            label="Refresh Logs",
            style=discord.ButtonStyle.primary,
            row=1,
        )
        refresh_btn.callback = self._on_refresh
        self.add_item(refresh_btn)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.requester_id:
            await interaction.response.send_message(
                embed=make_feedback_embed(
                    "[x] Panel Locked",
                    "Only the staff member who opened this panel can use its buttons.",
                    ERROR_DARK,
                ),
                ephemeral=True,
            )
            return False

        # Re-check live staff list on every click
        allowed, is_ha = await self.cog._get_access_tier(interaction.user)
        if not allowed:
            await interaction.response.send_message(
                embed=make_feedback_embed(
                    "[x] Access Revoked",
                    "You are no longer on the allowed moderation list.",
                    ERROR_DARK,
                ),
                ephemeral=True,
            )
            return False

        self.can_high_mod = is_ha
        self._build_buttons()
        return True

    async def _open_modal(
        self,
        interaction: discord.Interaction,
        action: Literal["WARN", "MUTE", "KICK", "BAN"],
    ):
        if action in {"KICK", "BAN"} and not self.can_high_mod:
            await interaction.response.send_message(
                embed=make_feedback_embed(
                    "[x] High Admin Required",
                    "Moderators can only **Warn** and **Mute**. **Kick** and **Ban** require High Admin or Owner.",
                    ERROR_DARK,
                ),
                ephemeral=True,
            )
            return
        await interaction.response.send_modal(PanelActionModal(self, action))

    async def _on_warn(self, interaction: discord.Interaction):
        await self._open_modal(interaction, "WARN")

    async def _on_mute(self, interaction: discord.Interaction):
        await self._open_modal(interaction, "MUTE")

    async def _on_kick(self, interaction: discord.Interaction):
        await self._open_modal(interaction, "KICK")

    async def _on_ban(self, interaction: discord.Interaction):
        await self._open_modal(interaction, "BAN")

    async def _on_refresh(self, interaction: discord.Interaction):
        await interaction.response.defer()
        embed = await self.cog.build_user_panel_embed(
            guild=self.guild,
            actor=interaction.user,
            target_id=self.target_id,
            can_high_mod=self.can_high_mod,
        )
        await interaction.edit_original_response(embed=embed, view=self)

    async def execute_panel_action(
        self,
        *,
        interaction: discord.Interaction,
        action: Literal["WARN", "MUTE", "KICK", "BAN"],
        reason: str,
        duration_raw: str,
    ):
        await interaction.response.defer(ephemeral=True)
        allowed, is_ha = await self.cog._get_access_tier(interaction.user)
        if not allowed:
            await interaction.followup.send(
                embed=make_feedback_embed(
                    "[x] Access Denied",
                    "You are not on the allowed moderation list.",
                    ERROR_DARK,
                ),
                ephemeral=True,
            )
            return

        if action in {"KICK", "BAN"} and not is_ha:
            await interaction.followup.send(
                embed=make_feedback_embed(
                    "[x] High Admin Required",
                    "Moderators can only **Warn** and **Mute**. **Kick** and **Ban** require High Admin or Owner.",
                    ERROR_DARK,
                ),
                ephemeral=True,
            )
            return

        target_user: discord.abc.User | None = None
        if self.guild:
            target_user = self.guild.get_member(self.target_id)
            if target_user is None:
                try:
                    target_user = await self.guild.fetch_member(self.target_id)
                except discord.NotFound:
                    target_user = None
                except discord.HTTPException:
                    target_user = None

        if target_user is None:
            try:
                target_user = await self.cog.bot.fetch_user(self.target_id)
            except discord.NotFound:
                target_user = discord.Object(id=self.target_id)  # type: ignore[assignment]

        try:
            if action == "WARN":
                ok, msg = await self.cog._perform_warn(
                    guild=self.guild,
                    moderator=interaction.user,
                    target=target_user,
                    reason=reason,
                )
            elif action == "MUTE":
                if self.guild is None or not isinstance(target_user, discord.Member):
                    ok, msg = False, "Target must be an active member in the server to mute."
                else:
                    ok, msg = await self.cog._perform_mute(
                        guild=self.guild,
                        moderator=interaction.user,
                        target=target_user,
                        duration_raw=duration_raw,
                        reason=reason,
                    )
            elif action == "KICK":
                if self.guild is None or not isinstance(target_user, discord.Member):
                    ok, msg = False, "Target must be an active member in the server to kick."
                else:
                    ok, msg = await self.cog._perform_kick(
                        guild=self.guild,
                        moderator=interaction.user,
                        target=target_user,
                        reason=reason,
                    )
            elif action == "BAN":
                if self.guild is None:
                    ok, msg = False, "Ban requires a server context."
                else:
                    ok, msg = await self.cog._perform_ban(
                        guild=self.guild,
                        moderator=interaction.user,
                        target=target_user,
                        delete_days=0,
                        reason=reason,
                    )
            else:
                ok, msg = False, "Unknown action."
        except discord.Forbidden:
            ok, msg = False, "Discord rejected the action due to missing bot permissions or role hierarchy."
        except discord.HTTPException as exc:
            ok, msg = False, f"Discord API error: `{exc}`"

        self.can_high_mod = is_ha
        self._build_buttons()

        panel_embed = await self.cog.build_user_panel_embed(
            guild=self.guild,
            actor=interaction.user,
            target_id=self.target_id,
            can_high_mod=self.can_high_mod,
        )
        if interaction.message:
            await interaction.message.edit(embed=panel_embed, view=self)

        await interaction.followup.send(
            embed=make_feedback_embed(
                f"[+] {action} Executed" if ok else "[!] Action Failed",
                msg,
                JUNIPER_RED if ok else ERROR_DARK,
            ),
            ephemeral=True,
        )


class Moderation(commands.Cog):
    """Moderation commands & panel backed directly by Discord channels/threads as source of truth."""

    def __init__(self, bot: commands.Bot):
        self.bot = bot

    async def _resolve_modlog_channel(self) -> discord.TextChannel:
        channel = self.bot.get_channel(MODLOG_CHANNEL_ID)
        if channel is None:
            channel = await self.bot.fetch_channel(MODLOG_CHANNEL_ID)
        if not isinstance(channel, discord.TextChannel):
            raise RuntimeError(f"Modlog channel `{MODLOG_CHANNEL_ID}` is not a text channel.")
        return channel

    async def _resolve_staff_thread(self) -> discord.Thread:
        thread = self.bot.get_channel(STAFF_THREAD_ID)
        if thread is None:
            thread = await self.bot.fetch_channel(STAFF_THREAD_ID)
        if not isinstance(thread, discord.Thread):
            raise RuntimeError(f"Staff thread `{STAFF_THREAD_ID}` is not a forum/text thread.")
        if thread.parent_id and thread.parent_id != STAFF_FORUM_CHANNEL_ID:
            raise RuntimeError(
                f"Thread `{STAFF_THREAD_ID}` is not inside forum `{STAFF_FORUM_CHANNEL_ID}`."
            )
        return thread

    async def _get_staff_state(
        self,
    ) -> tuple[discord.Thread, discord.Message | None, list[int], list[int]]:
        """Read the latest staff list state directly from the thread message history."""
        thread = await self._resolve_staff_thread()
        bot_id = self.bot.user.id if self.bot.user else None

        async for message in thread.history(limit=25):
            if bot_id is not None and message.author.id != bot_id:
                continue
            if "high admins" in message.content.lower() or "moderators" in message.content.lower():
                high_admins, moderators = _parse_staff_lists(message.content)
                return thread, message, high_admins, moderators

        return thread, None, [], []

    async def _save_staff_state(
        self,
        thread: discord.Thread,
        existing_msg: discord.Message | None,
        high_admins: list[int],
        moderators: list[int],
    ) -> None:
        formatted = _format_staff_lists(high_admins, moderators)
        if existing_msg is not None:
            await existing_msg.edit(content=formatted)
        else:
            await thread.send(content=formatted)

    async def _add_high_admin(self, user_id: int) -> tuple[bool, str]:
        thread, msg, high_admins, moderators = await self._get_staff_state()
        if user_id in high_admins:
            return False, f"`{user_id}` is already listed under **High Admins**."

        if user_id in moderators:
            moderators.remove(user_id)
        high_admins.append(user_id)

        await self._save_staff_state(thread, msg, high_admins, moderators)
        return True, f"Added `{user_id}` to **High Admins** in <#{STAFF_THREAD_ID}>."

    async def _add_moderator(self, user_id: int) -> tuple[bool, str]:
        thread, msg, high_admins, moderators = await self._get_staff_state()
        if user_id in high_admins:
            return False, f"`{user_id}` is already a **High Admin** (higher access than Moderator)."
        if user_id in moderators:
            return False, f"`{user_id}` is already listed under **Moderators**."

        moderators.append(user_id)
        await self._save_staff_state(thread, msg, high_admins, moderators)
        return True, f"Added `{user_id}` to **Moderators** in <#{STAFF_THREAD_ID}>."

    async def _remove_staff(self, user_id: int) -> tuple[bool, str]:
        thread, msg, high_admins, moderators = await self._get_staff_state()
        removed_from: list[str] = []

        if user_id in high_admins:
            high_admins.remove(user_id)
            removed_from.append("High Admins")
        if user_id in moderators:
            moderators.remove(user_id)
            removed_from.append("Moderators")

        if not removed_from:
            return False, f"`{user_id}` is not on the **High Admins** or **Moderators** list."

        await self._save_staff_state(thread, msg, high_admins, moderators)
        return True, (
            f"Removed `{user_id}` from **{', '.join(removed_from)}** in <#{STAFF_THREAD_ID}>."
        )

    async def _get_access_tier(self, user: discord.abc.User | None) -> tuple[bool, bool]:
        """Return (can_moderate, is_high_admin_or_owner)."""
        if user is None:
            return False, False
        if user.id == OWNER_ID:
            return True, True
        _, _, high_admins, moderators = await self._get_staff_state()
        is_ha = user.id in high_admins
        is_mod = user.id in moderators
        return (is_ha or is_mod), is_ha

    async def _can_moderate(self, user: discord.abc.User | None) -> bool:
        allowed, _ = await self._get_access_tier(user)
        return allowed

    async def _is_high_admin_or_owner(self, user: discord.abc.User | None) -> bool:
        _, is_ha = await self._get_access_tier(user)
        return is_ha

    async def build_user_panel_embed(
        self,
        *,
        guild: discord.Guild | None,
        actor: discord.abc.User,
        target_id: int,
        can_high_mod: bool,
    ) -> discord.Embed:
        channel = await self._resolve_modlog_channel()
        all_cases = await self._fetch_all_cases(channel)

        user_cases = [
            (case_num, embed)
            for case_num, _, embed in all_cases
            if _extract_target_id(embed) == target_id
        ]
        active_count = sum(1 for _, e in user_cases if not _is_voided(e))
        voided_count = len(user_cases) - active_count

        target_mention = f"<@{target_id}>"
        if guild:
            member = guild.get_member(target_id)
            if member:
                target_mention = f"{member.mention} (`{member}`)"

        tier_label = "High Admin / Owner" if can_high_mod else "Moderator"
        allowed_actions = "**Warn, Mute, Kick, Ban**" if can_high_mod else "**Warn, Mute**"

        if not user_cases:
            logs_block = "*No modlog cases found for this user.*"
        else:
            lines: list[str] = []
            for case_num, embed in user_cases[-12:]:
                action = _extract_action(embed)
                voided = _is_voided(embed)
                reason = _get_field_value(embed, "Reason")
                if reason == "N/A":
                    reason = _get_field_value(embed, "Original Reason")
                reason = reason.replace("\n", " ")
                if len(reason) > 75:
                    reason = reason[:72] + "..."
                tag = "[VOIDED] " if voided else ""
                lines.append(f"• {tag}**Case #{case_num}** (`{action}`) — {reason}")
            logs_block = "\n".join(lines)

        description = (
            f"**Target:** {target_mention} (`{target_id}`)\n"
            f"**Your Tier:** `{tier_label}` | **Allowed Actions:** {allowed_actions}\n"
            f"**Modlogs:** `{active_count}` active | `{voided_count}` voided\n"
            "----------------------------------------\n"
            f"**Modlog History**\n{logs_block}"
        )
        embed = make_feedback_embed(
            f"[JUNIPER] Moderation Panel • `{target_id}`",
            description,
            JUNIPER_RED,
        )
        embed.set_footer(text=f"Requested by {actor} • Modlogs from #{MODLOG_CHANNEL_ID}")
        return embed

    async def _build_modhelp_embed(self, user: discord.abc.User | None) -> discord.Embed:
        _, is_ha = await self._get_access_tier(user)
        role_label = "Owner / High Admin" if is_ha else "Moderator"

        description = (
            f"**Your Access:** `{role_label}`\n"
            "**Storage & Cache Model:** Zero local cache files. Case numbers and user histories are "
            f"scanned live from modlogs in <#{MODLOG_CHANNEL_ID}>, and allowed staff IDs are read "
            f"live from thread <#{STAFF_THREAD_ID}> in forum <#{STAFF_FORUM_CHANNEL_ID}>.\n"
            "**Command Prefixes:** Both `!` prefix commands and `/` slash commands work.\n"
            "----------------------------------------\n"
            "**User Moderation Panel**\n"
            "• `!<@user>` or `!<user_id>` — Open the interactive panel showing all modlogs for that user "
            "and action buttons (`Warn`, `Mute` for Moderators; `Warn`, `Mute`, `Kick`, `Ban` for High Admins/Owner).\n"
            "----------------------------------------\n"
            "**Moderation Actions**\n"
            "• `!warn` / `/warn <member> [reason]` — Log a warning case.\n"
            "• `!mute` / `/mute <member> [duration] [reason]` — Timeout a member (`10m`, `2h`, `7d`, `1w`; max `28d`).\n"
            "• `!kick` / `/kick <member> [reason]` — Kick a member and log a case.\n"
            "• `!ban` / `/ban <user> [delete_days] [reason]` — Ban a user (`0-7` days message purge) and log a case.\n"
            "• `!softban` / `/softban <member> [delete_days] [reason]` — Ban then immediately unban to purge messages (`1-7` days).\n"
            "----------------------------------------\n"
            "**Case Lookup, Editing & Voiding**\n"
            "• `!cases` / `/cases <user_id>` — Show active cases for a user (voided cases are excluded).\n"
            "• `!editcase` / `/editcase <case_number> <reason>` — Update a case's reason in the modlog channel.\n"
            "• `!delcase` / `/delcase <case_number> [reason]` — Turn the modlog embed red (`#991b1b`) and void it from active user history without deleting the audit log."
        )

        if is_ha:
            description += (
                "\n----------------------------------------\n"
                "**Staff Access Commands (High Admin / Owner)**\n"
                "• `!allowmod` / `/allowmod <user_or_id>` — Add a user ID under `Moderators:`.\n"
                "• `!allowhighmod` (alias `!allowadmin`) / `/allowhighmod <user_or_id>` — Add a user ID under `High Admins:`.\n"
                "• `!removemod` / `/removemod <user_or_id>` — Remove a user ID from both staff lists."
            )

        return make_feedback_embed("[JUNIPER] Moderation Guide", description, JUNIPER_RED)

    async def _fetch_all_cases(
        self, channel: discord.TextChannel
    ) -> list[tuple[int, discord.Message, discord.Embed]]:
        """Scan modlog channel history without storing state in a local cache file."""
        cases: list[tuple[int, discord.Message, discord.Embed]] = []
        async for message in channel.history(limit=None):
            if self.bot.user and message.author.id != self.bot.user.id:
                continue
            for embed in message.embeds:
                case_num = _extract_case_number(embed)
                if case_num is not None:
                    cases.append((case_num, message, embed))
                    break
        cases.sort(key=lambda item: item[0])
        return cases

    async def _get_next_case_number(self, channel: discord.TextChannel) -> int:
        cases = await self._fetch_all_cases(channel)
        if not cases:
            return 1
        return cases[-1][0] + 1

    async def _find_case(
        self, channel: discord.TextChannel, case_number: int
    ) -> tuple[discord.Message, discord.Embed] | None:
        async for message in channel.history(limit=None):
            if self.bot.user and message.author.id != self.bot.user.id:
                continue
            for embed in message.embeds:
                if _extract_case_number(embed) == case_number:
                    return message, embed
        return None

    async def _create_modlog(
        self,
        *,
        action: ActionType,
        target: discord.abc.User,
        moderator: discord.abc.User,
        reason: str,
        guild: discord.Guild | None = None,
        duration_text: str | None = None,
    ) -> tuple[int, discord.Message]:
        channel = await self._resolve_modlog_channel()
        case_number = await self._get_next_case_number(channel)
        embed = _build_case_embed(
            case_number=case_number,
            action=action,
            target=target,
            moderator=moderator,
            reason=reason,
            guild=guild,
            duration_text=duration_text,
            voided=False,
        )
        msg = await channel.send(embed=embed)
        return case_number, msg

    async def _check_hierarchy(
        self,
        actor: discord.abc.User,
        target: discord.Member,
        guild: discord.Guild,
    ) -> str | None:
        if self.bot.user and target.id == self.bot.user.id:
            return "You cannot moderate Juniper."
        if target.id == OWNER_ID and actor.id != OWNER_ID:
            return "You cannot moderate the bot owner."
        if target.id == guild.owner_id:
            return "You cannot moderate the server owner."

        bot_id = self.bot.user.id if self.bot.user else None
        bot_member = guild.me or (guild.get_member(bot_id) if bot_id else None)
        if bot_member and target.top_role >= bot_member.top_role and bot_member.id != guild.owner_id:
            return "My highest role is not high enough to moderate that member."

        if isinstance(actor, discord.Member) and actor.id != guild.owner_id and actor.id != OWNER_ID:
            if target.top_role >= actor.top_role:
                return "You cannot moderate a member with an equal or higher role."

        return None

    async def _perform_warn(
        self,
        *,
        guild: discord.Guild | None,
        moderator: discord.abc.User,
        target: discord.abc.User,
        reason: str,
    ) -> tuple[bool, str]:
        case_num, _ = await self._create_modlog(
            action="WARN",
            target=target,
            moderator=moderator,
            reason=reason,
            guild=guild,
        )
        return True, f"Warned **{target}** (`{target.id}`) — **Case #{case_num}** logged."

    async def _perform_mute(
        self,
        *,
        guild: discord.Guild,
        moderator: discord.abc.User,
        target: discord.Member,
        duration_raw: str,
        reason: str,
    ) -> tuple[bool, str]:
        err = await self._check_hierarchy(moderator, target, guild)
        if err:
            return False, err

        try:
            delta = _parse_duration(duration_raw)
        except ValueError as exc:
            return False, str(exc)

        assert delta is not None
        until = discord.utils.utcnow() + delta
        await target.timeout(until, reason=f"[{moderator}] {reason}")

        case_num, _ = await self._create_modlog(
            action="MUTE",
            target=target,
            moderator=moderator,
            reason=reason,
            guild=guild,
            duration_text=duration_raw.strip(),
        )
        return True, (
            f"Muted **{target}** (`{target.id}`) for `{duration_raw.strip()}` — "
            f"**Case #{case_num}** logged."
        )

    async def _perform_kick(
        self,
        *,
        guild: discord.Guild,
        moderator: discord.abc.User,
        target: discord.Member,
        reason: str,
    ) -> tuple[bool, str]:
        err = await self._check_hierarchy(moderator, target, guild)
        if err:
            return False, err

        await target.kick(reason=f"[{moderator}] {reason}")
        case_num, _ = await self._create_modlog(
            action="KICK",
            target=target,
            moderator=moderator,
            reason=reason,
            guild=guild,
        )
        return True, f"Kicked **{target}** (`{target.id}`) — **Case #{case_num}** logged."

    async def _perform_ban(
        self,
        *,
        guild: discord.Guild,
        moderator: discord.abc.User,
        target: discord.abc.User,
        delete_days: int,
        reason: str,
    ) -> tuple[bool, str]:
        if isinstance(target, discord.Member):
            err = await self._check_hierarchy(moderator, target, guild)
            if err:
                return False, err

        delete_seconds = max(0, min(7, delete_days)) * 86400
        await guild.ban(
            target,
            reason=f"[{moderator}] {reason}",
            delete_message_seconds=delete_seconds,
        )
        case_num, _ = await self._create_modlog(
            action="BAN",
            target=target,
            moderator=moderator,
            reason=reason,
            guild=guild,
        )
        return True, f"Banned **{target}** (`{target.id}`) — **Case #{case_num}** logged."

    async def _perform_softban(
        self,
        *,
        guild: discord.Guild,
        moderator: discord.abc.User,
        target: discord.Member,
        delete_days: int,
        reason: str,
    ) -> tuple[bool, str]:
        err = await self._check_hierarchy(moderator, target, guild)
        if err:
            return False, err

        delete_seconds = max(1, min(7, delete_days)) * 86400
        softban_reason = f"[SOFTBAN by {moderator}] {reason}"
        await guild.ban(target, reason=softban_reason, delete_message_seconds=delete_seconds)
        await guild.unban(target, reason=f"[SOFTBAN UNBAN by {moderator}] {reason}")

        case_num, _ = await self._create_modlog(
            action="SOFTBAN",
            target=target,
            moderator=moderator,
            reason=reason,
            guild=guild,
            duration_text=f"Purged {max(1, min(7, delete_days))}d",
        )
        return True, (
            f"Softbanned **{target}** (`{target.id}`) — "
            f"**Case #{case_num}** logged."
        )

    async def _perform_history(self, user_id: int) -> discord.Embed:
        channel = await self._resolve_modlog_channel()
        all_cases = await self._fetch_all_cases(channel)

        active_cases: list[tuple[int, discord.Embed]] = []
        voided_count = 0

        for case_num, _, embed in all_cases:
            if _extract_target_id(embed) == user_id:
                if _is_voided(embed):
                    voided_count += 1
                else:
                    active_cases.append((case_num, embed))

        if not active_cases:
            desc = f"No active modlog cases found for user ID `{user_id}`."
            if voided_count:
                desc += f"\n*({voided_count} voided case(s) excluded)*"
            return make_feedback_embed(
                f"[MODLOG] History for `{user_id}`",
                desc,
                JUNIPER_RED,
            )

        lines: list[str] = []
        for case_num, embed in active_cases[-15:]:
            action = _extract_action(embed)
            reason = _get_field_value(embed, "Reason").replace("\n", " ")
            if len(reason) > 90:
                reason = reason[:87] + "..."
            lines.append(f"**Case #{case_num}** • `{action}` — {reason}")

        summary = (
            f"**Active Cases:** `{len(active_cases)}` | **Voided:** `{voided_count}`\n"
            "----------------------------------------\n"
            + "\n".join(lines)
        )
        return make_feedback_embed(
            f"[MODLOG] History for `{user_id}`",
            summary,
            JUNIPER_RED,
        )

    async def _perform_edit_case(
        self,
        *,
        case_number: int,
        new_reason: str,
        editor: discord.abc.User,
    ) -> tuple[bool, str]:
        channel = await self._resolve_modlog_channel()
        found = await self._find_case(channel, case_number)
        if not found:
            return False, f"Case `#{case_number}` was not found in <#{MODLOG_CHANNEL_ID}>."

        message, embed = found
        updated = embed.copy()
        _set_field_value(updated, "Reason", new_reason.strip())
        _set_field_value(updated, "Last Edited By", f"{editor} (`{editor.id}`)")
        updated.timestamp = discord.utils.utcnow()

        await message.edit(embed=updated)
        return True, f"Updated **Case #{case_number}** in <#{MODLOG_CHANNEL_ID}>."

    async def _perform_delete_case(
        self,
        *,
        case_number: int,
        deleter: discord.abc.User,
        void_reason: str | None = None,
    ) -> tuple[bool, str]:
        """Turn the modlog embed red and void it from user history rather than erasing the log."""
        channel = await self._resolve_modlog_channel()
        found = await self._find_case(channel, case_number)
        if not found:
            return False, f"Case `#{case_number}` was not found in <#{MODLOG_CHANNEL_ID}>."

        message, embed = found
        if _is_voided(embed):
            if embed.color != ERROR_DARK:
                updated = embed.copy()
                updated.color = ERROR_DARK
                await message.edit(embed=updated)
            return False, f"Case `#{case_number}` is already **voided**."

        action = _extract_action(embed)
        target_id = _extract_target_id(embed)
        target_display = _get_field_value(embed, "Target")
        mod_display = _get_field_value(embed, "Moderator")
        orig_reason = _get_field_value(embed, "Reason")
        duration_val = _get_field_value(embed, "Duration")
        server_val = _get_field_value(embed, "Server")

        voided_embed = discord.Embed(
            title=f"[VOIDED - CASE #{case_number}] | {action}",
            color=ERROR_DARK,
            timestamp=discord.utils.utcnow(),
        )
        voided_embed.add_field(
            name="Target",
            value=target_display if target_display != "N/A" else f"Unknown (`{target_id}`)",
            inline=True,
        )
        voided_embed.add_field(
            name="Moderator",
            value=mod_display,
            inline=True,
        )
        voided_embed.add_field(
            name="Status",
            value="`VOIDED`",
            inline=True,
        )
        if duration_val != "N/A":
            voided_embed.add_field(name="Duration", value=duration_val, inline=True)
        if server_val != "N/A":
            voided_embed.add_field(name="Server", value=server_val, inline=True)

        voided_embed.add_field(name="Original Reason", value=orig_reason, inline=False)
        voided_embed.add_field(
            name="Voided By",
            value=(
                f"{deleter} (`{deleter.id}`)"
                + (f"\n**Note:** {void_reason.strip()}" if void_reason and void_reason.strip() else "")
            ),
            inline=False,
        )
        if embed.thumbnail and embed.thumbnail.url:
            voided_embed.set_thumbnail(url=embed.thumbnail.url)
        voided_embed.set_footer(text=f"Juniper Modlogs • Case #{case_number} (Voided)")

        await message.edit(embed=voided_embed)
        return True, (
            f"Voided **Case #{case_number}** (embed turned red and excluded from active history)."
        )

    # ------------------------------------------------------------------
    # Dynamic !<@user> or !<user_id> User Panel Listener
    # ------------------------------------------------------------------

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        if message.author.bot:
            return
        if not self.bot.user:
            return

        prefix = self.bot.command_prefix
        if not isinstance(prefix, str) or not message.content.startswith(prefix):
            return

        arg = message.content[len(prefix) :].strip()
        if not arg:
            return

        # Only trigger the user panel when the argument is a mention or numeric ID
        is_mention = arg.startswith("<@") and arg.endswith(">")
        is_numeric_id = arg.isdigit()
        if not (is_mention or is_numeric_id):
            return

        target_id = _parse_user_id(arg)
        if target_id is None:
            return

        allowed, is_ha = await self._get_access_tier(message.author)
        if not allowed:
            await message.channel.send(
                embed=make_feedback_embed(
                    "[x] Access Denied",
                    "You are not on the allowed moderation list.",
                    ERROR_DARK,
                )
            )
            return

        panel_embed = await self.build_user_panel_embed(
            guild=message.guild,
            actor=message.author,
            target_id=target_id,
            can_high_mod=is_ha,
        )
        view = UserModPanelView(
            cog=self,
            guild=message.guild,
            requester_id=message.author.id,
            target_id=target_id,
            can_high_mod=is_ha,
        )
        await message.channel.send(embed=panel_embed, view=view)

    # ------------------------------------------------------------------
    # Help Commands (!modhelp & /modhelp)
    # ------------------------------------------------------------------

    @commands.command(name="modhelp", aliases=["mhelp", "modguide"])
    async def modhelp_prefix(self, ctx: commands.Context):
        if not await self._can_moderate(ctx.author):
            await ctx.send(
                embed=make_feedback_embed(
                    "[x] Access Denied",
                    "User is not on the allowed moderation list.",
                    ERROR_DARK,
                )
            )
            return
        embed = await self._build_modhelp_embed(ctx.author)
        await ctx.send(embed=embed)

    @app_commands.command(name="modhelp", description="Show how Juniper moderation, modlogs, and staff lists work.")
    async def modhelp_slash(self, interaction: discord.Interaction):
        if not await self._can_moderate(interaction.user):
            await interaction.response.send_message(
                embed=make_feedback_embed(
                    "[x] Access Denied",
                    "User is not on the allowed moderation list.",
                    ERROR_DARK,
                ),
                ephemeral=True,
            )
            return
        await interaction.response.defer(ephemeral=True)
        embed = await self._build_modhelp_embed(interaction.user)
        await interaction.followup.send(embed=embed, ephemeral=True)

    # ------------------------------------------------------------------
    # Staff List Commands (!allowmod, !allowhighmod / !allowadmin, !removemod)
    # ------------------------------------------------------------------

    @commands.command(name="allowmod")
    async def allowmod_prefix(self, ctx: commands.Context, target: str):
        if not await self._is_high_admin_or_owner(ctx.author):
            await ctx.send(embed=make_feedback_embed("[x] Access Denied", "Only High Admins or the owner can manage staff access.", ERROR_DARK))
            return
        uid = _parse_user_id(target)
        if uid is None:
            await ctx.send(embed=make_feedback_embed("[!] Invalid User", "Provide a valid user mention or user ID.", WARN_AMBER))
            return
        ok, msg = await self._add_moderator(uid)
        await ctx.send(embed=make_feedback_embed("[+] Staff Updated" if ok else "[!] Notice", msg, JUNIPER_RED if ok else WARN_AMBER))

    @commands.command(name="allowhighmod", aliases=["allowadmin"])
    async def allowhighmod_prefix(self, ctx: commands.Context, target: str):
        if not await self._is_high_admin_or_owner(ctx.author):
            await ctx.send(embed=make_feedback_embed("[x] Access Denied", "Only High Admins or the owner can manage staff access.", ERROR_DARK))
            return
        uid = _parse_user_id(target)
        if uid is None:
            await ctx.send(embed=make_feedback_embed("[!] Invalid User", "Provide a valid user mention or user ID.", WARN_AMBER))
            return
        ok, msg = await self._add_high_admin(uid)
        await ctx.send(embed=make_feedback_embed("[+] Staff Updated" if ok else "[!] Notice", msg, JUNIPER_RED if ok else WARN_AMBER))

    @commands.command(name="removemod")
    async def removemod_prefix(self, ctx: commands.Context, target: str):
        if not await self._is_high_admin_or_owner(ctx.author):
            await ctx.send(embed=make_feedback_embed("[x] Access Denied", "Only High Admins or the owner can manage staff access.", ERROR_DARK))
            return
        uid = _parse_user_id(target)
        if uid is None:
            await ctx.send(embed=make_feedback_embed("[!] Invalid User", "Provide a valid user mention or user ID.", WARN_AMBER))
            return
        ok, msg = await self._remove_staff(uid)
        await ctx.send(embed=make_feedback_embed("[+] Staff Updated" if ok else "[!] Notice", msg, JUNIPER_RED if ok else WARN_AMBER))

    @app_commands.command(name="allowmod", description="Add a user ID to the Moderators list.")
    @app_commands.describe(user="User mention or Discord user ID")
    async def allowmod_slash(self, interaction: discord.Interaction, user: str):
        if not await self._is_high_admin_or_owner(interaction.user):
            await interaction.response.send_message(
                embed=make_feedback_embed("[x] Access Denied", "Only High Admins or the owner can manage staff access.", ERROR_DARK),
                ephemeral=True,
            )
            return
        uid = _parse_user_id(user)
        if uid is None:
            await interaction.response.send_message(
                embed=make_feedback_embed("[!] Invalid User", "Provide a valid user mention or user ID.", WARN_AMBER),
                ephemeral=True,
            )
            return
        await interaction.response.defer(ephemeral=True)
        ok, msg = await self._add_moderator(uid)
        await interaction.followup.send(
            embed=make_feedback_embed("[+] Staff Updated" if ok else "[!] Notice", msg, JUNIPER_RED if ok else WARN_AMBER),
            ephemeral=True,
        )

    @app_commands.command(name="allowhighmod", description="Add a user ID to the High Admins list.")
    @app_commands.describe(user="User mention or Discord user ID")
    async def allowhighmod_slash(self, interaction: discord.Interaction, user: str):
        if not await self._is_high_admin_or_owner(interaction.user):
            await interaction.response.send_message(
                embed=make_feedback_embed("[x] Access Denied", "Only High Admins or the owner can manage staff access.", ERROR_DARK),
                ephemeral=True,
            )
            return
        uid = _parse_user_id(user)
        if uid is None:
            await interaction.response.send_message(
                embed=make_feedback_embed("[!] Invalid User", "Provide a valid user mention or user ID.", WARN_AMBER),
                ephemeral=True,
            )
            return
        await interaction.response.defer(ephemeral=True)
        ok, msg = await self._add_high_admin(uid)
        await interaction.followup.send(
            embed=make_feedback_embed("[+] Staff Updated" if ok else "[!] Notice", msg, JUNIPER_RED if ok else WARN_AMBER),
            ephemeral=True,
        )

    @app_commands.command(name="removemod", description="Remove a user ID from Moderators and High Admins.")
    @app_commands.describe(user="User mention or Discord user ID")
    async def removemod_slash(self, interaction: discord.Interaction, user: str):
        if not await self._is_high_admin_or_owner(interaction.user):
            await interaction.response.send_message(
                embed=make_feedback_embed("[x] Access Denied", "Only High Admins or the owner can manage staff access.", ERROR_DARK),
                ephemeral=True,
            )
            return
        uid = _parse_user_id(user)
        if uid is None:
            await interaction.response.send_message(
                embed=make_feedback_embed("[!] Invalid User", "Provide a valid user mention or user ID.", WARN_AMBER),
                ephemeral=True,
            )
            return
        await interaction.response.defer(ephemeral=True)
        ok, msg = await self._remove_staff(uid)
        await interaction.followup.send(
            embed=make_feedback_embed("[+] Staff Updated" if ok else "[!] Notice", msg, JUNIPER_RED if ok else WARN_AMBER),
            ephemeral=True,
        )

    # ------------------------------------------------------------------
    # Prefix Commands (!warn, !mute, !kick, !ban, !softban, !cases, !editcase, !delcase)
    # ------------------------------------------------------------------

    @commands.command(name="warn")
    async def warn_prefix(
        self, ctx: commands.Context, member: discord.User, *, reason: str = "No reason provided"
    ):
        if not await self._can_moderate(ctx.author):
            await ctx.send(embed=make_feedback_embed("[x] Access Denied", "User is not on the allowed moderation list.", ERROR_DARK))
            return
        ok, msg = await self._perform_warn(guild=ctx.guild, moderator=ctx.author, target=member, reason=reason)
        await ctx.send(embed=make_feedback_embed("[+] Warn Logged" if ok else "[!] Notice", msg, JUNIPER_RED if ok else WARN_AMBER))

    @commands.command(name="mute", aliases=["timeout"])
    async def mute_prefix(
        self,
        ctx: commands.Context,
        member: discord.Member,
        duration: str = "10m",
        *,
        reason: str = "No reason provided",
    ):
        if ctx.guild is None:
            await ctx.send(embed=make_feedback_embed("[!] Guild Required", "Run `/mute` or `!mute` inside a server.", WARN_AMBER))
            return
        if not await self._can_moderate(ctx.author):
            await ctx.send(embed=make_feedback_embed("[x] Access Denied", "User is not on the allowed moderation list.", ERROR_DARK))
            return
        ok, msg = await self._perform_mute(
            guild=ctx.guild, moderator=ctx.author, target=member, duration_raw=duration, reason=reason
        )
        await ctx.send(embed=make_feedback_embed("[+] Member Muted" if ok else "[!] Action Failed", msg, JUNIPER_RED if ok else ERROR_DARK))

    @commands.command(name="kick")
    async def kick_prefix(
        self, ctx: commands.Context, member: discord.Member, *, reason: str = "No reason provided"
    ):
        if ctx.guild is None:
            await ctx.send(embed=make_feedback_embed("[!] Guild Required", "Run `/kick` or `!kick` inside a server.", WARN_AMBER))
            return
        _, is_ha = await self._get_access_tier(ctx.author)
        if not is_ha:
            await ctx.send(embed=make_feedback_embed("[x] Access Denied", "Only High Admins or the owner can kick.", ERROR_DARK))
            return
        ok, msg = await self._perform_kick(guild=ctx.guild, moderator=ctx.author, target=member, reason=reason)
        await ctx.send(embed=make_feedback_embed("[+] Member Kicked" if ok else "[!] Action Failed", msg, JUNIPER_RED if ok else ERROR_DARK))

    @commands.command(name="ban")
    async def ban_prefix(
        self,
        ctx: commands.Context,
        user: discord.User,
        delete_days: int = 0,
        *,
        reason: str = "No reason provided",
    ):
        if ctx.guild is None:
            await ctx.send(embed=make_feedback_embed("[!] Guild Required", "Run `/ban` or `!ban` inside a server.", WARN_AMBER))
            return
        _, is_ha = await self._get_access_tier(ctx.author)
        if not is_ha:
            await ctx.send(embed=make_feedback_embed("[x] Access Denied", "Only High Admins or the owner can ban.", ERROR_DARK))
            return
        target: discord.abc.User = ctx.guild.get_member(user.id) or user
        ok, msg = await self._perform_ban(
            guild=ctx.guild, moderator=ctx.author, target=target, delete_days=delete_days, reason=reason
        )
        await ctx.send(embed=make_feedback_embed("[+] User Banned" if ok else "[!] Action Failed", msg, JUNIPER_RED if ok else ERROR_DARK))

    @commands.command(name="softban")
    async def softban_prefix(
        self,
        ctx: commands.Context,
        member: discord.Member,
        delete_days: int = 1,
        *,
        reason: str = "No reason provided",
    ):
        if ctx.guild is None:
            await ctx.send(embed=make_feedback_embed("[!] Guild Required", "Run `/softban` or `!softban` inside a server.", WARN_AMBER))
            return
        _, is_ha = await self._get_access_tier(ctx.author)
        if not is_ha:
            await ctx.send(embed=make_feedback_embed("[x] Access Denied", "Only High Admins or the owner can softban.", ERROR_DARK))
            return
        ok, msg = await self._perform_softban(
            guild=ctx.guild, moderator=ctx.author, target=member, delete_days=delete_days, reason=reason
        )
        await ctx.send(embed=make_feedback_embed("[+] Member Softbanned" if ok else "[!] Action Failed", msg, JUNIPER_RED if ok else ERROR_DARK))

    @commands.command(name="cases", aliases=["modlogs", "history"])
    async def history_prefix(self, ctx: commands.Context, user_id: int):
        if not await self._can_moderate(ctx.author):
            await ctx.send(embed=make_feedback_embed("[x] Access Denied", "User is not on the allowed moderation list.", ERROR_DARK))
            return
        embed = await self._perform_history(user_id)
        await ctx.send(embed=embed)

    @commands.command(name="editcase")
    async def editcase_prefix(self, ctx: commands.Context, case_number: int, *, new_reason: str):
        if not await self._can_moderate(ctx.author):
            await ctx.send(embed=make_feedback_embed("[x] Access Denied", "User is not on the allowed moderation list.", ERROR_DARK))
            return
        ok, msg = await self._perform_edit_case(case_number=case_number, new_reason=new_reason, editor=ctx.author)
        await ctx.send(embed=make_feedback_embed("[+] Case Edited" if ok else "[!] Notice", msg, JUNIPER_RED if ok else WARN_AMBER))

    @commands.command(name="delcase", aliases=["voidcase"])
    async def delcase_prefix(
        self, ctx: commands.Context, case_number: int, *, void_reason: str | None = None
    ):
        if not await self._can_moderate(ctx.author):
            await ctx.send(embed=make_feedback_embed("[x] Access Denied", "User is not on the allowed moderation list.", ERROR_DARK))
            return
        ok, msg = await self._perform_delete_case(
            case_number=case_number, deleter=ctx.author, void_reason=void_reason
        )
        await ctx.send(embed=make_feedback_embed("[+] Case Voided" if ok else "[!] Notice", msg, JUNIPER_RED if ok else WARN_AMBER))

    # ------------------------------------------------------------------
    # Slash Commands (/warn, /mute, /kick, /ban, /softban, /cases, /editcase, /delcase)
    # ------------------------------------------------------------------

    @app_commands.command(name="warn", description="Issue a warning and log a case.")
    @app_commands.describe(member="User to warn", reason="Reason for the warning")
    async def warn_slash(
        self, interaction: discord.Interaction, member: discord.User, reason: str = "No reason provided"
    ):
        if not await self._can_moderate(interaction.user):
            await interaction.response.send_message(
                embed=make_feedback_embed("[x] Access Denied", "User is not on the allowed moderation list.", ERROR_DARK),
                ephemeral=True,
            )
            return
        await interaction.response.defer(ephemeral=True)
        ok, msg = await self._perform_warn(guild=interaction.guild, moderator=interaction.user, target=member, reason=reason)
        await interaction.followup.send(
            embed=make_feedback_embed("[+] Warn Logged" if ok else "[!] Notice", msg, JUNIPER_RED if ok else WARN_AMBER),
            ephemeral=True,
        )

    @app_commands.command(name="mute", description="Timeout/mute a server member and log a case.")
    @app_commands.describe(member="Member to mute", duration="Duration (e.g. 10m, 2h, 7d, 1w)", reason="Reason for the mute")
    async def mute_slash(
        self,
        interaction: discord.Interaction,
        member: discord.Member,
        duration: str = "10m",
        reason: str = "No reason provided",
    ):
        if interaction.guild is None:
            await interaction.response.send_message(
                embed=make_feedback_embed("[!] Guild Required", "This command requires a server context.", WARN_AMBER),
                ephemeral=True,
            )
            return
        if not await self._can_moderate(interaction.user):
            await interaction.response.send_message(
                embed=make_feedback_embed("[x] Access Denied", "User is not on the allowed moderation list.", ERROR_DARK),
                ephemeral=True,
            )
            return
        await interaction.response.defer(ephemeral=True)
        ok, msg = await self._perform_mute(
            guild=interaction.guild, moderator=interaction.user, target=member, duration_raw=duration, reason=reason
        )
        await interaction.followup.send(
            embed=make_feedback_embed("[+] Member Muted" if ok else "[!] Action Failed", msg, JUNIPER_RED if ok else ERROR_DARK),
            ephemeral=True,
        )

    @app_commands.command(name="kick", description="Kick a server member and log a case.")
    @app_commands.describe(member="Member to kick", reason="Reason for the kick")
    async def kick_slash(
        self, interaction: discord.Interaction, member: discord.Member, reason: str = "No reason provided"
    ):
        if interaction.guild is None:
            await interaction.response.send_message(
                embed=make_feedback_embed("[!] Guild Required", "This command requires a server context.", WARN_AMBER),
                ephemeral=True,
            )
            return
        _, is_ha = await self._get_access_tier(interaction.user)
        if not is_ha:
            await interaction.response.send_message(
                embed=make_feedback_embed("[x] Access Denied", "Only High Admins or the owner can kick.", ERROR_DARK),
                ephemeral=True,
            )
            return
        await interaction.response.defer(ephemeral=True)
        ok, msg = await self._perform_kick(guild=interaction.guild, moderator=interaction.user, target=member, reason=reason)
        await interaction.followup.send(
            embed=make_feedback_embed("[+] Member Kicked" if ok else "[!] Action Failed", msg, JUNIPER_RED if ok else ERROR_DARK),
            ephemeral=True,
        )

    @app_commands.command(name="ban", description="Ban a user from the server and log a case.")
    @app_commands.describe(user="User to ban", delete_days="Days of messages to delete (0-7)", reason="Reason for the ban")
    async def ban_slash(
        self,
        interaction: discord.Interaction,
        user: discord.User,
        delete_days: int = 0,
        reason: str = "No reason provided",
    ):
        if interaction.guild is None:
            await interaction.response.send_message(
                embed=make_feedback_embed("[!] Guild Required", "This command requires a server context.", WARN_AMBER),
                ephemeral=True,
            )
            return
        _, is_ha = await self._get_access_tier(interaction.user)
        if not is_ha:
            await interaction.response.send_message(
                embed=make_feedback_embed("[x] Access Denied", "Only High Admins or the owner can ban.", ERROR_DARK),
                ephemeral=True,
            )
            return
        await interaction.response.defer(ephemeral=True)
        target: discord.abc.User = interaction.guild.get_member(user.id) or user
        ok, msg = await self._perform_ban(
            guild=interaction.guild, moderator=interaction.user, target=target, delete_days=delete_days, reason=reason
        )
        await interaction.followup.send(
            embed=make_feedback_embed("[+] User Banned" if ok else "[!] Action Failed", msg, JUNIPER_RED if ok else ERROR_DARK),
            ephemeral=True,
        )

    @app_commands.command(name="softban", description="Ban then immediately unban a member to purge recent messages.")
    @app_commands.describe(member="Member to softban", delete_days="Days of messages to purge (1-7)", reason="Reason for the softban")
    async def softban_slash(
        self,
        interaction: discord.Interaction,
        member: discord.Member,
        delete_days: int = 1,
        reason: str = "No reason provided",
    ):
        if interaction.guild is None:
            await interaction.response.send_message(
                embed=make_feedback_embed("[!] Guild Required", "This command requires a server context.", WARN_AMBER),
                ephemeral=True,
            )
            return
        _, is_ha = await self._get_access_tier(interaction.user)
        if not is_ha:
            await interaction.response.send_message(
                embed=make_feedback_embed("[x] Access Denied", "Only High Admins or the owner can softban.", ERROR_DARK),
                ephemeral=True,
            )
            return
        await interaction.response.defer(ephemeral=True)
        ok, msg = await self._perform_softban(
            guild=interaction.guild, moderator=interaction.user, target=member, delete_days=delete_days, reason=reason
        )
        await interaction.followup.send(
            embed=make_feedback_embed("[+] Member Softbanned" if ok else "[!] Action Failed", msg, JUNIPER_RED if ok else ERROR_DARK),
            ephemeral=True,
        )

    @app_commands.command(name="cases", description="Lookup active modlog cases for a user ID.")
    @app_commands.describe(user_id="Discord user ID to look up")
    async def history_slash(self, interaction: discord.Interaction, user_id: str):
        if not await self._can_moderate(interaction.user):
            await interaction.response.send_message(
                embed=make_feedback_embed("[x] Access Denied", "User is not on the allowed moderation list.", ERROR_DARK),
                ephemeral=True,
            )
            return
        if not user_id.isdigit():
            await interaction.response.send_message(
                embed=make_feedback_embed("[!] Invalid ID", "Provide a numeric Discord user ID.", WARN_AMBER),
                ephemeral=True,
            )
            return
        await interaction.response.defer(ephemeral=True)
        embed = await self._perform_history(int(user_id))
        await interaction.followup.send(embed=embed, ephemeral=True)

    @app_commands.command(name="editcase", description="Edit the reason on an existing modlog case.")
    @app_commands.describe(case_number="Case number to edit", reason="Updated reason")
    async def editcase_slash(self, interaction: discord.Interaction, case_number: int, reason: str):
        if not await self._can_moderate(interaction.user):
            await interaction.response.send_message(
                embed=make_feedback_embed("[x] Access Denied", "User is not on the allowed moderation list.", ERROR_DARK),
                ephemeral=True,
            )
            return
        await interaction.response.defer(ephemeral=True)
        ok, msg = await self._perform_edit_case(case_number=case_number, new_reason=reason, editor=interaction.user)
        await interaction.followup.send(
            embed=make_feedback_embed("[+] Case Edited" if ok else "[!] Notice", msg, JUNIPER_RED if ok else WARN_AMBER),
            ephemeral=True,
        )

    @app_commands.command(name="delcase", description="Void a modlog case (turns embed red and removes from active history).")
    @app_commands.describe(case_number="Case number to void", reason="Optional note explaining why the case is voided")
    async def delcase_slash(
        self, interaction: discord.Interaction, case_number: int, reason: str | None = None
    ):
        if not await self._can_moderate(interaction.user):
            await interaction.response.send_message(
                embed=make_feedback_embed("[x] Access Denied", "User is not on the allowed moderation list.", ERROR_DARK),
                ephemeral=True,
            )
            return
        await interaction.response.defer(ephemeral=True)
        ok, msg = await self._perform_delete_case(
            case_number=case_number, deleter=interaction.user, void_reason=reason
        )
        await interaction.followup.send(
            embed=make_feedback_embed("[+] Case Voided" if ok else "[!] Notice", msg, JUNIPER_RED if ok else WARN_AMBER),
            ephemeral=True,
        )


async def setup(bot: commands.Bot):
    await bot.add_cog(Moderation(bot))
