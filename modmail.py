from __future__ import annotations

import re
from typing import Literal

import discord
from discord import app_commands
from discord.ext import commands

try:
    from main import ERROR_DARK, JUNIPER_RED, OWNER_ID, WARN_AMBER, make_feedback_embed
except ImportError:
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


MODMAIL_DEST_CHANNEL_ID = 1579912617621725355
MAILBAN_FORUM_CHANNEL_ID = 1579904543905284196
MAILBAN_THREAD_ID = 1579913825493192776

CategoryType = Literal["Bug Report", "Appeal", "Report", "Apply", "Other"]

CATEGORY_PROMPTS: dict[CategoryType, tuple[str, str, discord.Color]] = {
    "Bug Report": (
        "[JUNIPER] Modmail — Bug Report",
        (
            "Please send **ALL** of the following details in **ONE MESSAGE**:\n"
            "• **What happened?** Describe the bug clearly.\n"
            "• **Steps to reproduce:** How can we trigger it?\n"
            "• **Expected vs. actual result:** What should happen vs. what happened?\n"
            "• **Proof / Media:** Attach screenshots or clips if helpful.\n\n"
            "*Send your single message now, or pick another category below.*"
        ),
        WARN_AMBER,
    ),
    "Appeal": (
        "[JUNIPER] Modmail — Punishment Appeal",
        (
            "Please send **ALL** of the following details in **ONE MESSAGE**:\n"
            "• **Punishment & Case/Date:** What action are you appealing and when?\n"
            "• **Your explanation / side of the story:** Why should we reconsider?\n"
            "• **Context / Proof:** Any relevant context or uncropped evidence.\n\n"
            "*Send your single message now, or pick another category below.*"
        ),
        WARN_AMBER,
    ),
    "Report": (
        "[JUNIPER] Modmail — User / Rule Report",
        (
            "Please send **ALL** of the following details in **ONE MESSAGE**:\n"
            "• **Who are you reporting?** Include their username and User ID.\n"
            "• **Why are you reporting them?** Explain what rule was broken and what happened.\n"
            "• **Uncropped proof:** Send proof that is **uncropped** (full screen/context, no heavy cropping).\n\n"
            "*Send your single message now, or pick another category below.*"
        ),
        JUNIPER_RED,
    ),
    "Apply": (
        "[JUNIPER] Modmail — Staff / Team Application",
        (
            "Please send **ALL** of the following details in **ONE MESSAGE**:\n"
            "• **Role / Position:** What are you applying for?\n"
            "• **About you & experience:** Your age/timezone, relevant experience, and activity.\n"
            "• **Why you:** Why should we pick you and how do you handle situations?\n\n"
            "*Send your single message now, or pick another category below.*"
        ),
        JUNIPER_RED,
    ),
    "Other": (
        "[JUNIPER] Modmail — General Inquiry",
        (
            "Please send your full message in **ONE MESSAGE**.\n"
            "• Include clear details, IDs, or links/attachments so staff can assist you quickly.\n\n"
            "*Send your single message now, or pick another category below.*"
        ),
        JUNIPER_RED,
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
        return "**[JUNIPER] MODMAIL BAN LIST**\n----------------------------------------\nBanned Users:\n*None*"
    lines = "\n".join(f"[x] `{uid}`" for uid in banned_ids)
    return f"**[JUNIPER] MODMAIL BAN LIST**\n----------------------------------------\nBanned Users:\n{lines}"


def _build_welcome_embed() -> discord.Embed:
    return make_feedback_embed(
        "[JUNIPER] Modmail Center",
        (
            "Select a category from the menu below to start a modmail submission.\n\n"
            "• **Bug Report** — Report glitches or broken features\n"
            "• **Appeal** — Appeal a moderation action\n"
            "• **Report** — Report a user or rule violation *(uncropped proof)*\n"
            "• **Apply** — Submit an application\n"
            "• **Other** — General questions or anything else\n\n"
            "After you select an option, send your response in **ONE MESSAGE**."
        ),
        JUNIPER_RED,
    )


class EditDraftModal(discord.ui.Modal, title="Edit Modmail Message"):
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
                description=f"Open {cat} instructions",
                default=(cat == selected),
            )
            for cat in ("Bug Report", "Appeal", "Report", "Apply", "Other")
        ]
        super().__init__(
            placeholder="Choose a modmail category...",
            min_values=1,
            max_values=1,
            options=options,
            row=0,
        )
        self.session = session

    async def callback(self, interaction: discord.Interaction):
        if interaction.user.id != self.session.user_id:
            await interaction.response.send_message(
                embed=make_feedback_embed(
                    "[x] Not Your Panel",
                    "Open your own DM with Juniper to start modmail.",
                    ERROR_DARK,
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
                label="[+] Confirm & Send",
                style=discord.ButtonStyle.success,
                row=1,
            )
            confirm_btn.callback = self._on_confirm
            self.add_item(confirm_btn)

            edit_btn = discord.ui.Button(
                label="[~] Edit Message",
                style=discord.ButtonStyle.secondary,
                row=1,
            )
            edit_btn.callback = self._on_edit_modal
            self.add_item(edit_btn)

            cancel_btn = discord.ui.Button(
                label="[-] Cancel",
                style=discord.ButtonStyle.danger,
                row=1,
            )
            cancel_btn.callback = self._on_cancel
            self.add_item(cancel_btn)

    def build_category_embed(self) -> discord.Embed:
        assert self.category is not None
        title, desc, color = CATEGORY_PROMPTS[self.category]
        return make_feedback_embed(title, desc, color)

    def build_confirm_embed(self) -> discord.Embed:
        cat_label = self.category or "Other"
        body = self.draft_text if self.draft_text else "*[No text provided — attachment(s) only]*"
        if len(body) > 3400:
            body = body[:3397] + "..."

        att_line = ""
        if self.draft_attachments:
            att_line = "\n\n**Attachments:**\n" + "\n".join(f"• {url}" for url in self.draft_attachments)

        return make_feedback_embed(
            f"[JUNIPER] Confirm Modmail — {cat_label}",
            (
                "Please review your message below. Click **Confirm & Send** to forward it to staff, "
                "or **Edit Message** to change it.\n"
                "----------------------------------------\n"
                f"{body}{att_line}"
            ),
            WARN_AMBER,
        )

    async def _on_confirm(self, interaction: discord.Interaction):
        if interaction.user.id != self.user_id:
            await interaction.response.send_message(
                embed=make_feedback_embed(
                    "[x] Not Your Panel",
                    "This panel belongs to another user.",
                    ERROR_DARK,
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
            done_embed = make_feedback_embed(
                "[+] Modmail Sent",
                f"Your **{self.category or 'Other'}** modmail has been delivered to staff for review.",
                JUNIPER_RED,
            )
            await interaction.edit_original_response(embed=done_embed, view=self)
            self.stop()
        else:
            err_embed = make_feedback_embed(
                "[!] Delivery Failed",
                status_msg,
                ERROR_DARK,
            )
            await interaction.followup.send(embed=err_embed, ephemeral=True)

    async def _on_edit_modal(self, interaction: discord.Interaction):
        if interaction.user.id != self.user_id:
            await interaction.response.send_message(
                embed=make_feedback_embed(
                    "[x] Not Your Panel",
                    "This panel belongs to another user.",
                    ERROR_DARK,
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
                embed=make_feedback_embed(
                    "[x] Not Your Panel",
                    "This panel belongs to another user.",
                    ERROR_DARK,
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
    """DM modmail intake with confirmation/editing and owner-managed modmail ban list."""

    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.active_sessions: dict[int, ModmailSessionView] = {}

    async def _resolve_mailban_thread(self) -> discord.Thread:
        thread = self.bot.get_channel(MAILBAN_THREAD_ID)
        if thread is None:
            thread = await self.bot.fetch_channel(MAILBAN_THREAD_ID)
        if not isinstance(thread, discord.Thread):
            raise RuntimeError(f"Mailban thread `{MAILBAN_THREAD_ID}` is not a thread.")
        if thread.parent_id and thread.parent_id != MAILBAN_FORUM_CHANNEL_ID:
            raise RuntimeError(
                f"Thread `{MAILBAN_THREAD_ID}` is not inside forum `{MAILBAN_FORUM_CHANNEL_ID}`."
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
            if "mail ban list" in low or "banned users" in low:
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
            embed = make_feedback_embed(
                "[x] Modmail Restricted",
                "You are banned from using modmail and cannot send messages.",
                ERROR_DARK,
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
            return False, f"`{user_id}` is already on the modmail ban list."
        banned_ids.append(user_id)
        await self._save_mailban_state(thread, msg, banned_ids)
        self.active_sessions.pop(user_id, None)
        return True, f"Banned `{user_id}` from modmail in <#{MAILBAN_THREAD_ID}>."

    async def _remove_mailban(self, user_id: int) -> tuple[bool, str]:
        thread, msg, banned_ids = await self._get_mailban_state()
        if user_id not in banned_ids:
            return False, f"`{user_id}` is not on the modmail ban list."
        banned_ids.remove(user_id)
        await self._save_mailban_state(thread, msg, banned_ids)
        return True, f"Unbanned `{user_id}` from modmail in <#{MAILBAN_THREAD_ID}>."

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
            title=f"[MODMAIL] {category}",
            description=body,
            color=JUNIPER_RED,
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
                name="Attachments / Proof",
                value="\n".join(f"• {url}" for url in attachment_urls[:10]),
                inline=False,
            )

        if hasattr(user, "display_avatar") and user.display_avatar:
            embed.set_thumbnail(url=user.display_avatar.url)

        embed.set_footer(text=f"Juniper Modmail • User ID: {user.id}")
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

        if await self.is_mailbanned(message.author.id):
            await message.channel.send(
                embed=make_feedback_embed(
                    "[x] Modmail Restricted",
                    "You are banned from modmail and cannot send messages.",
                    ERROR_DARK,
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
                embed=make_feedback_embed(
                    "[!] Draft Already Pending",
                    "Use **Confirm & Send** or **Edit Message** on your preview panel above, or **Cancel** to start over.",
                    WARN_AMBER,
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
                embed=make_feedback_embed("[x] Access Denied", f"Only `{OWNER_ID}` can ban from modmail.", ERROR_DARK)
            )
            return
        uid = _parse_user_id(target)
        if uid is None:
            await ctx.send(
                embed=make_feedback_embed("[!] Invalid User", "Provide a valid user mention or user ID.", WARN_AMBER)
            )
            return
        ok, msg = await self._add_mailban(uid)
        await ctx.send(
            embed=make_feedback_embed("[+] Mailban Updated" if ok else "[!] Notice", msg, JUNIPER_RED if ok else WARN_AMBER)
        )

    @commands.command(name="mailunban")
    async def mailunban_prefix(self, ctx: commands.Context, target: str):
        if not self._can_manage_mailbans(ctx.author):
            await ctx.send(
                embed=make_feedback_embed("[x] Access Denied", f"Only `{OWNER_ID}` can unban from modmail.", ERROR_DARK)
            )
            return
        uid = _parse_user_id(target)
        if uid is None:
            await ctx.send(
                embed=make_feedback_embed("[!] Invalid User", "Provide a valid user mention or user ID.", WARN_AMBER)
            )
            return
        ok, msg = await self._remove_mailban(uid)
        await ctx.send(
            embed=make_feedback_embed("[+] Mailban Updated" if ok else "[!] Notice", msg, JUNIPER_RED if ok else WARN_AMBER)
        )

    @app_commands.command(name="mailban", description="Ban a user from sending modmail (owner only).")
    @app_commands.describe(user="User mention or Discord user ID")
    async def mailban_slash(self, interaction: discord.Interaction, user: str):
        if not self._can_manage_mailbans(interaction.user):
            await interaction.response.send_message(
                embed=make_feedback_embed("[x] Access Denied", f"Only `{OWNER_ID}` can ban from modmail.", ERROR_DARK),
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
        ok, msg = await self._add_mailban(uid)
        await interaction.followup.send(
            embed=make_feedback_embed("[+] Mailban Updated" if ok else "[!] Notice", msg, JUNIPER_RED if ok else WARN_AMBER),
            ephemeral=True,
        )

    @app_commands.command(name="mailunban", description="Unban a user from sending modmail (owner only).")
    @app_commands.describe(user="User mention or Discord user ID")
    async def mailunban_slash(self, interaction: discord.Interaction, user: str):
        if not self._can_manage_mailbans(interaction.user):
            await interaction.response.send_message(
                embed=make_feedback_embed("[x] Access Denied", f"Only `{OWNER_ID}` can unban from modmail.", ERROR_DARK),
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
        ok, msg = await self._remove_mailban(uid)
        await interaction.followup.send(
            embed=make_feedback_embed("[+] Mailban Updated" if ok else "[!] Notice", msg, JUNIPER_RED if ok else WARN_AMBER),
            ephemeral=True,
        )


async def setup(bot: commands.Bot):
    await bot.add_cog(Modmail(bot))
