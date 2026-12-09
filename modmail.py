from __future__ import annotations

import re
from typing import Literal

import discord
from discord import app_commands
from discord.ext import commands

try:
    from main import (
        OWNER_ID,
        XM_ERROR,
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


MODMAIL_DEST_CHANNEL_ID = 1579912617621725355
MAILBAN_FORUM_CHANNEL_ID = 1579904543905284196
MAILBAN_THREAD_ID = 1579913825493192776

CategoryType = Literal["Bug Report", "Appeal", "Report", "Apply", "Other"]

CATEGORY_PROMPTS: dict[CategoryType, tuple[str, str, discord.Color]] = {
    "Bug Report": (
        "X Management • Modmail — Bug Report",
        (
            "Please provide **all** of the following details in **one single message**:\n"
            "• **Issue Summary:** Describe the bug or malfunction clearly.\n"
            "• **Steps to Reproduce:** How can staff replicate the issue?\n"
            "• **Expected vs. Actual Result:** What should occur versus what actually occurred?\n"
            "• **Supporting Media:** Attach screenshots or video clips if applicable.\n\n"
            "*Submit your single message now, or select a different category below.*"
        ),
        XM_WARNING,
    ),
    "Appeal": (
        "X Management • Modmail — Punishment Appeal",
        (
            "Please provide **all** of the following details in **one single message**:\n"
            "• **Action & Case / Date:** Which moderation action are you appealing, and when did it occur?\n"
            "• **Statement:** Explain your perspective and why the action should be reconsidered.\n"
            "• **Supporting Evidence:** Attach any relevant context or uncropped documentation.\n\n"
            "*Submit your single message now, or select a different category below.*"
        ),
        XM_WARNING,
    ),
    "Report": (
        "X Management • Modmail — User / Rule Report",
        (
            "Please provide **all** of the following details in **one single message**:\n"
            "• **Reported User:** Include their username and Discord User ID.\n"
            "• **Violation Details:** Explain which rule was violated and describe what occurred.\n"
            "• **Uncropped Evidence:** Attach **uncropped** screenshots or clips showing full context.\n\n"
            "*Submit your single message now, or select a different category below.*"
        ),
        XM_PRIMARY,
    ),
    "Apply": (
        "X Management • Modmail — Staff / Team Application",
        (
            "Please provide **all** of the following details in **one single message**:\n"
            "• **Role / Position:** Which position are you applying for?\n"
            "• **Background & Experience:** Include your timezone, relevant experience, and availability.\n"
            "• **Qualifications:** Explain why you are a strong fit and how you handle conflict.\n\n"
            "*Submit your single message now, or select a different category below.*"
        ),
        XM_PRIMARY,
    ),
    "Other": (
        "X Management • Modmail — General Inquiry",
        (
            "Please submit your full inquiry in **one single message**.\n"
            "• Include clear details, relevant IDs, or supporting attachments so staff can assist you promptly.\n\n"
            "*Submit your single message now, or select a different category below.*"
        ),
        XM_PRIMARY,
    ),
}

SNOWFLAKE_RE = re.compile(r"(\d{15,21})")


def _parse_user_id(raw: str | int) -> int | None:
    if isinstance(raw, int):
        return raw if raw > 0 else None
    match = SNOWFLAKE_RE.search(raw.strip())
    return int(match.group(1)) if match else None


def _parse_banned_ids(content: str) -> list[int]:
    ids: list[int] = []
    for raw_line in content.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        for match in SNOWFLAKE_RE.findall(line):
            uid = int(match)
            if uid not in ids:
                ids.append(uid)
    return ids


def _format_banned_ids(banned_ids: list[int]) -> str:
    if not banned_ids:
        return (
            "**X MANAGEMENT — MODMAIL BAN REGISTRY**\n"
            "----------------------------------------\n"
            "**Restricted Users:**\n*None*"
        )
    lines = "\n".join(f"• `{uid}`" for uid in banned_ids)
    return (
        "**X MANAGEMENT — MODMAIL BAN REGISTRY**\n"
        "----------------------------------------\n"
        f"**Restricted Users:**\n{lines}"
    )


def _build_welcome_embed() -> discord.Embed:
    return make_embed(
        "X Management • Modmail Center",
        (
            "Select a category from the menu below to initiate a modmail submission.\n\n"
            "• **Bug Report** — Report technical issues or broken features\n"
            "• **Appeal** — Submit a formal appeal for a moderation action\n"
            "• **Report** — Report a user or rule violation *(uncropped evidence required)*\n"
            "• **Apply** — Submit a staff or team application\n"
            "• **Other** — General inquiries or administrative assistance\n\n"
            "Once you select a category, send your complete submission in **one single message**."
        ),
        XM_PRIMARY,
    )


class EditDraftModal(discord.ui.Modal, title="Edit Modmail Submission"):
    def __init__(self, session: "ModmailSessionView"):
        super().__init__()
        self.session = session
        self.draft_input = discord.ui.TextInput(
            label="Updated Message",
            style=discord.TextStyle.paragraph,
            default=session.draft_text[:4000],
            required=True,
            max_length=4000,
        )
        self.add_item(self.draft_input)

    async def on_submit(self, interaction: discord.Interaction):
        if await self.session.cog._reject_if_mailbanned(interaction):
            return
        self.session.draft_text = self.draft_input.value.strip()
        self.session.stage = "CONFIRM"
        self.session.refresh_components()
        await interaction.response.edit_message(
            embed=self.session.build_confirm_embed(),
            view=self.session,
        )


class CategorySelect(discord.ui.Select):
    def __init__(self, session: "ModmailSessionView", selected: CategoryType | None = None):
        options = [
            discord.SelectOption(
                label=cat,
                value=cat,
                description=f"View {cat} submission requirements",
                default=(cat == selected),
            )
            for cat in ("Bug Report", "Appeal", "Report", "Apply", "Other")
        ]
        super().__init__(
            placeholder="Select a modmail category...",
            min_values=1,
            max_values=1,
            options=options,
            row=0,
        )
        self.session = session

    async def callback(self, interaction: discord.Interaction):
        if interaction.user.id != self.session.user_id:
            await interaction.response.send_message(
                embed=make_embed(
                    "Session Restricted",
                    "Open your own Direct Message with **X Management** to initiate a modmail session.",
                    XM_ERROR,
                ),
                ephemeral=True,
            )
            return
        if await self.session.cog._reject_if_mailbanned(interaction):
            return

        chosen: CategoryType = self.values[0]  # type: ignore[assignment]
        self.session.category = chosen
        self.session.stage = "AWAITING_MESSAGE"
        self.session.draft_text = ""
        self.session.draft_attachments = []
        self.session.refresh_components()
        await interaction.response.edit_message(
            embed=self.session.build_category_embed(),
            view=self.session,
        )


class ModmailSessionView(discord.ui.View):
    """Interactive DM modmail flow: Select Category -> Send One Message -> Confirm or Edit."""

    def __init__(self, cog: "Modmail", user_id: int):
        super().__init__(timeout=600)
        self.cog = cog
        self.user_id = user_id
        self.message: discord.Message | None = None
        self.category: CategoryType | None = None
        self.stage: Literal["SELECT", "AWAITING_MESSAGE", "CONFIRM", "SUBMITTED"] = "SELECT"
        self.draft_text: str = ""
        self.draft_attachments: list[str] = []
        self.refresh_components()

    async def on_timeout(self):
        for item in self.children:
            item.disabled = True  # type: ignore[attr-defined]
        if self.message is not None:
            try:
                await self.message.edit(view=self)
            except discord.HTTPException:
                pass
        if self.cog.active_sessions.get(self.user_id) is self:
            self.cog.active_sessions.pop(self.user_id, None)

    def refresh_components(self):
        self.clear_items()
        if self.stage == "SUBMITTED":
            return

        self.add_item(CategorySelect(self, selected=self.category))

        if self.stage == "CONFIRM":
            confirm_btn = discord.ui.Button(
                label="Confirm & Send",
                style=discord.ButtonStyle.success,
                row=1,
            )
            confirm_btn.callback = self._on_confirm
            self.add_item(confirm_btn)

            edit_btn = discord.ui.Button(
                label="Edit Message",
                style=discord.ButtonStyle.secondary,
                row=1,
            )
            edit_btn.callback = self._on_edit_modal
            self.add_item(edit_btn)

            cancel_btn = discord.ui.Button(
                label="Cancel",
                style=discord.ButtonStyle.danger,
                row=1,
            )
            cancel_btn.callback = self._on_cancel
            self.add_item(cancel_btn)

    def build_category_embed(self) -> discord.Embed:
        assert self.category is not None
        title, desc, color = CATEGORY_PROMPTS[self.category]
        return make_embed(title, desc, color)

    def build_confirm_embed(self) -> discord.Embed:
        cat_label = self.category or "Other"
        body = self.draft_text if self.draft_text else "*[No text provided — attachment(s) only]*"
        if len(body) > 3400:
            body = body[:3397] + "..."

        att_line = ""
        if self.draft_attachments:
            att_line = "\n\n**Attachments:**\n" + "\n".join(f"• {url}" for url in self.draft_attachments)

        return make_embed(
            f"X Management • Review Submission ({cat_label})",
            (
                "Please verify your submission below. Select **Confirm & Send** to transmit it to staff, "
                "or **Edit Message** to revise your text.\n"
                "----------------------------------------\n"
                f"{body}{att_line}"
            ),
            XM_WARNING,
        )

    async def _on_confirm(self, interaction: discord.Interaction):
        if interaction.user.id != self.user_id:
            await interaction.response.send_message(
                embed=make_embed(
                    "Session Restricted",
                    "This submission panel belongs to another user.",
                    XM_ERROR,
                ),
                ephemeral=True,
            )
            return
        if await self.cog._reject_if_mailbanned(interaction):
            return

        await interaction.response.defer()
        sent_ok, status_msg = await self.cog._forward_modmail(
            user=interaction.user,
            category=self.category or "Other",
            content=self.draft_text,
            attachment_urls=self.draft_attachments,
        )

        if sent_ok:
            self.stage = "SUBMITTED"
            self.refresh_components()
            self.cog.active_sessions.pop(self.user_id, None)
            done_embed = make_embed(
                "Modmail Dispatched",
                f"Your **{self.category or 'Other'}** submission has been delivered to **X Management** staff for review.",
                XM_SUCCESS,
            )
            await interaction.edit_original_response(embed=done_embed, view=self)
            self.stop()
        else:
            err_embed = make_embed(
                "Transmission Failed",
                status_msg,
                XM_ERROR,
            )
            await interaction.followup.send(embed=err_embed, ephemeral=True)

    async def _on_edit_modal(self, interaction: discord.Interaction):
        if interaction.user.id != self.user_id:
            await interaction.response.send_message(
                embed=make_embed(
                    "Session Restricted",
                    "This submission panel belongs to another user.",
                    XM_ERROR,
                ),
                ephemeral=True,
            )
            return
        if await self.cog._reject_if_mailbanned(interaction):
            return

        await interaction.response.send_modal(EditDraftModal(self))

    async def _on_cancel(self, interaction: discord.Interaction):
        if interaction.user.id != self.user_id:
            await interaction.response.send_message(
                embed=make_embed(
                    "Session Restricted",
                    "This submission panel belongs to another user.",
                    XM_ERROR,
                ),
                ephemeral=True,
            )
            return
        self.stage = "SELECT"
        self.category = None
        self.draft_text = ""
        self.draft_attachments = []
        self.refresh_components()
        await interaction.response.edit_message(embed=_build_welcome_embed(), view=self)


class Modmail(commands.Cog):
    """X Management DM modmail intake with confirmation/editing and stateless ban registry."""

    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.active_sessions: dict[int, ModmailSessionView] = {}

    async def _resolve_mailban_thread(self) -> discord.Thread:
        thread = self.bot.get_channel(MAILBAN_THREAD_ID)
        if thread is None:
            thread = await self.bot.fetch_channel(MAILBAN_THREAD_ID)
        if not isinstance(thread, discord.Thread):
            raise RuntimeError(f"Mailban thread `{MAILBAN_THREAD_ID}` is not a valid thread.")
        if thread.parent_id and thread.parent_id != MAILBAN_FORUM_CHANNEL_ID:
            raise RuntimeError(
                f"Thread `{MAILBAN_THREAD_ID}` is not inside channel `{MAILBAN_FORUM_CHANNEL_ID}`."
            )
        if thread.archived:
            try:
                await thread.edit(archived=False)
            except discord.HTTPException:
                pass
        return thread

    async def _get_mailban_state(self) -> tuple[discord.Thread, discord.Message | None, list[int]]:
        thread = await self._resolve_mailban_thread()
        bot_id = self.bot.user.id if self.bot.user else None

        async for message in thread.history(limit=50):
            if bot_id is not None and message.author.id != bot_id:
                continue
            low = message.content.lower()
            if "mail ban" in low or "banned users" in low or "restricted users" in low:
                return thread, message, _parse_banned_ids(message.content)

        return thread, None, []

    async def _save_mailban_state(
        self,
        thread: discord.Thread,
        existing_msg: discord.Message | None,
        banned_ids: list[int],
    ) -> None:
        formatted = _format_banned_ids(banned_ids)
        if existing_msg is not None:
            await existing_msg.edit(content=formatted)
        else:
            await thread.send(content=formatted)

    async def is_mailbanned(self, user_id: int) -> bool:
        try:
            _, _, banned_ids = await self._get_mailban_state()
            return user_id in banned_ids
        except Exception:
            return False

    async def _reject_if_mailbanned(self, interaction: discord.Interaction) -> bool:
        if await self.is_mailbanned(interaction.user.id):
            embed = make_embed(
                "Modmail Access Restricted",
                "Your account is restricted from using **X Management** modmail.",
                XM_ERROR,
            )
            if interaction.response.is_done():
                await interaction.followup.send(embed=embed, ephemeral=True)
            else:
                await interaction.response.send_message(embed=embed, ephemeral=True)
            return True
        return False

    async def _add_mailban(self, user_id: int) -> tuple[bool, str]:
        thread, msg, banned_ids = await self._get_mailban_state()
        if user_id in banned_ids:
            return False, f"`{user_id}` is already listed in the modmail ban registry."
        banned_ids.append(user_id)
        await self._save_mailban_state(thread, msg, banned_ids)
        self.active_sessions.pop(user_id, None)
        return True, f"Restricted `{user_id}` from **X Management** modmail in <#{MAILBAN_THREAD_ID}>."

    async def _remove_mailban(self, user_id: int) -> tuple[bool, str]:
        thread, msg, banned_ids = await self._get_mailban_state()
        if user_id not in banned_ids:
            return False, f"`{user_id}` is not listed in the modmail ban registry."
        banned_ids.remove(user_id)
        await self._save_mailban_state(thread, msg, banned_ids)
        return True, f"Restored modmail access for `{user_id}` in <#{MAILBAN_THREAD_ID}>."

    def _can_manage_mailbans(self, user: discord.abc.User | None) -> bool:
        return user is not None and user.id == OWNER_ID

    async def _resolve_dest_channel(self) -> discord.TextChannel:
        channel = self.bot.get_channel(MODMAIL_DEST_CHANNEL_ID)
        if channel is None:
            channel = await self.bot.fetch_channel(MODMAIL_DEST_CHANNEL_ID)
        if not isinstance(channel, discord.TextChannel):
            raise RuntimeError(f"Modmail destination `{MODMAIL_DEST_CHANNEL_ID}` is not a text channel.")
        return channel

    async def _forward_modmail(
        self,
        *,
        user: discord.abc.User,
        category: CategoryType | str,
        content: str,
        attachment_urls: list[str],
    ) -> tuple[bool, str]:
        try:
            dest = await self._resolve_dest_channel()
        except Exception as exc:
            return False, str(exc)

        body = content.strip() if content.strip() else "*[No text body — see attachments]*"
        if len(body) > 3500:
            body = body[:3497] + "..."

        embed = discord.Embed(
            title=f"X Management • Modmail ({category})",
            description=body,
            color=XM_PRIMARY,
            timestamp=discord.utils.utcnow(),
        )
        embed.add_field(
            name="Sender",
            value=f"{user} (`{user.id}`)",
            inline=True,
        )
        embed.add_field(
            name="Category",
            value=f"`{category}`",
            inline=True,
        )

        if attachment_urls:
            embed.add_field(
                name="Attachments / Evidence",
                value="\n".join(f"• {url}" for url in attachment_urls[:10]),
                inline=False,
            )

        if hasattr(user, "display_avatar") and user.display_avatar:
            embed.set_thumbnail(url=user.display_avatar.url)

        embed.set_footer(text=f"X Management Modmail • Sender ID: {user.id}")
        await dest.send(embed=embed)
        return True, "Sent."

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        if message.author.bot:
            return
        if message.guild is not None:
            return

        prefix = self.bot.command_prefix
        if isinstance(prefix, str) and message.content.startswith(prefix):
            return

        # Respect module lock state from main.py for non-owner users
        if message.author.id != OWNER_ID and await is_module_locked(self.bot, "modmail"):
            await message.channel.send(
                embed=make_embed(
                    "Module Locked",
                    "The **`Modmail`** module is currently locked by **X Management**.",
                    XM_WARNING,
                )
            )
            return

        if await self.is_mailbanned(message.author.id):
            await message.channel.send(
                embed=make_embed(
                    "Modmail Access Restricted",
                    "Your account is restricted from using **X Management** modmail.",
                    XM_ERROR,
                )
            )
            return

        session = self.active_sessions.get(message.author.id)

        if session is not None and session.stage == "AWAITING_MESSAGE":
            session.draft_text = message.content.strip()
            session.draft_attachments = [att.url for att in message.attachments]
            session.stage = "CONFIRM"
            session.refresh_components()
            confirm_msg = await message.channel.send(
                embed=session.build_confirm_embed(),
                view=session,
            )
            session.message = confirm_msg
            return

        if session is not None and session.stage == "CONFIRM":
            await message.channel.send(
                embed=make_embed(
                    "Submission Pending Review",
                    "Use **Confirm & Send** or **Edit Message** on your review panel above, or **Cancel** to reset.",
                    XM_WARNING,
                )
            )
            return

        new_session = ModmailSessionView(cog=self, user_id=message.author.id)
        self.active_sessions[message.author.id] = new_session
        panel_msg = await message.channel.send(embed=_build_welcome_embed(), view=new_session)
        new_session.message = panel_msg

    @commands.command(name="mailban")
    async def mailban_prefix(self, ctx: commands.Context, target: str):
        if not self._can_manage_mailbans(ctx.author):
            await ctx.send(
                embed=make_embed("Access Denied", f"This command is restricted to `{OWNER_ID}`.", XM_ERROR)
            )
            return
        uid = _parse_user_id(target)
        if uid is None:
            await ctx.send(
                embed=make_embed("Invalid User", "Provide a valid user mention or Discord user ID.", XM_WARNING)
            )
            return
        ok, msg = await self._add_mailban(uid)
        await ctx.send(
            embed=make_embed("Mailban Registry Updated" if ok else "Notice", msg, XM_SUCCESS if ok else XM_WARNING)
        )

    @commands.command(name="mailunban")
    async def mailunban_prefix(self, ctx: commands.Context, target: str):
        if not self._can_manage_mailbans(ctx.author):
            await ctx.send(
                embed=make_embed("Access Denied", f"This command is restricted to `{OWNER_ID}`.", XM_ERROR)
            )
            return
        uid = _parse_user_id(target)
        if uid is None:
            await ctx.send(
                embed=make_embed("Invalid User", "Provide a valid user mention or Discord user ID.", XM_WARNING)
            )
            return
        ok, msg = await self._remove_mailban(uid)
        await ctx.send(
            embed=make_embed("Mailban Registry Updated" if ok else "Notice", msg, XM_SUCCESS if ok else XM_WARNING)
        )

    @app_commands.command(name="mailban", description="Restrict a user from submitting X Management modmail (Owner Only).")
    @app_commands.describe(user="User mention or Discord user ID")
    async def mailban_slash(self, interaction: discord.Interaction, user: str):
        if not self._can_manage_mailbans(interaction.user):
            await interaction.response.send_message(
                embed=make_embed("Access Denied", f"This command is restricted to `{OWNER_ID}`.", XM_ERROR),
                ephemeral=True,
            )
            return
        uid = _parse_user_id(user)
        if uid is None:
            await interaction.response.send_message(
                embed=make_embed("Invalid User", "Provide a valid user mention or Discord user ID.", XM_WARNING),
                ephemeral=True,
            )
            return
        await interaction.response.defer(ephemeral=True)
        ok, msg = await self._add_mailban(uid)
        await interaction.followup.send(
            embed=make_embed("Mailban Registry Updated" if ok else "Notice", msg, XM_SUCCESS if ok else XM_WARNING),
            ephemeral=True,
        )

    @app_commands.command(name="mailunban", description="Restore a user's access to X Management modmail (Owner Only).")
    @app_commands.describe(user="User mention or Discord user ID")
    async def mailunban_slash(self, interaction: discord.Interaction, user: str):
        if not self._can_manage_mailbans(interaction.user):
            await interaction.response.send_message(
                embed=make_embed("Access Denied", f"This command is restricted to `{OWNER_ID}`.", XM_ERROR),
                ephemeral=True,
            )
            return
        uid = _parse_user_id(user)
        if uid is None:
            await interaction.response.send_message(
                embed=make_embed("Invalid User", "Provide a valid user mention or Discord user ID.", XM_WARNING),
                ephemeral=True,
            )
            return
        await interaction.response.defer(ephemeral=True)
        ok, msg = await self._remove_mailban(uid)
        await interaction.followup.send(
            embed=make_embed("Mailban Registry Updated" if ok else "Notice", msg, XM_SUCCESS if ok else XM_WARNING),
            ephemeral=True,
        )


async def setup(bot: commands.Bot):
    await bot.add_cog(Modmail(bot))
```[cite: 1]
