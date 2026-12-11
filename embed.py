from __future__ import annotations

from datetime import datetime, timezone
import re
from typing import Any

import discord
from discord import app_commands
from discord.ext import commands

import main as xm

STAFF_FORUM_CHANNEL_ID = 1579904543905284196
STAFF_THREAD_ID = 1579906177527980124

XM_RED = getattr(xm, "XM_PRIMARY", discord.Color.from_rgb(200, 25, 35))
XM_RED_DARK = getattr(xm, "XM_ERROR", discord.Color.from_rgb(136, 18, 24))
XM_RED_WARN = getattr(xm, "XM_WARNING", discord.Color.from_rgb(218, 165, 32))
XM_SUCCESS = getattr(xm, "XM_SUCCESS", discord.Color.from_rgb(34, 139, 87))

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


def _btn_emoji(key: str) -> discord.PartialEmoji | None:
    raw = EMOJIS.get(key)
    return discord.PartialEmoji.from_str(raw) if raw else None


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


def _is_valid_url(value: str | None) -> bool:
    if not value:
        return False
    cleaned = value.strip()
    return cleaned.startswith(("http://", "https://")) and " " not in cleaned


def _parse_hex_color(raw: str | None) -> tuple[bool, discord.Color, str]:
    """Parse hex color like '#C81923' or 'C81923'. Empty resets to XM_RED."""
    if not raw or not raw.strip():
        return True, XM_RED, "#C81923"
    cleaned = raw.strip().lstrip("#")
    if not re.fullmatch(r"[0-9a-fA-F]{6}", cleaned):
        return False, XM_RED, raw.strip()
    color_int = int(cleaned, 16)
    return True, discord.Color(color_int), f"#{cleaned.upper()}"


def _resolve_bot_author_defaults(
    bot: commands.Client | None,
    guild: discord.Guild | None,
) -> tuple[str | None, str | None]:
    """Return (bot_name, bot_avatar_url) for empty author fields."""
    if bot is None or bot.user is None:
        return None, None

    member = guild.me if (guild is not None and guild.me is not None) else None
    name = getattr(member, "display_name", None) or bot.user.display_name or bot.user.name
    avatar_asset = getattr(member, "display_avatar", None) or bot.user.display_avatar
    avatar_url = avatar_asset.url if avatar_asset is not None else None
    return name, avatar_url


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
        try:
            await thread.edit(archived=False)
        except Exception:
            pass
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
        print(f"[EMBED STAFF CHECK ERROR] {exc}")
        return False


def _builder_notice_embed(title: str, description: str, color: discord.Color = XM_RED) -> discord.Embed:
    if color == XM_SUCCESS:
        icon = EMOJIS["check"]
    elif color == XM_RED_WARN:
        icon = EMOJIS["warning"]
    elif color == XM_RED_DARK:
        icon = EMOJIS["no"]
    else:
        icon = EMOJIS["info"]

    emb = discord.Embed(
        title=f"{icon} X Management • {title}",
        description=description,
        color=color,
        timestamp=datetime.now(timezone.utc),
    )
    emb.set_footer(text="X Management • Discohook-Style Embed Builder")
    return emb


class EmbedDraft:
    """Holds the live state of the embed being built."""

    def __init__(self):
        self.reset()

    def reset(self) -> None:
        self.title: str | None = None
        self.title_url: str | None = None
        self.description: str | None = None
        self.color: discord.Color = XM_RED
        self.color_hex: str = "#C81923"
        self.author_name: str | None = None
        self.author_url: str | None = None
        self.author_icon_url: str | None = None
        self.thumbnail_url: str | None = None
        self.image_url: str | None = None
        self.footer_text: str | None = None
        self.footer_icon_url: str | None = None
        self.timestamp: bool = False
        self.fields: list[tuple[str, str, bool]] = []
        self.target_channel_id: int | None = None

    def has_any_content(self) -> bool:
        return any(
            [
                bool(self.title and self.title.strip()),
                bool(self.description and self.description.strip()),
                bool(self.author_name and self.author_name.strip()),
                bool(self.author_icon_url and self.author_icon_url.strip()),
                bool(self.footer_text and self.footer_text.strip()),
                bool(self.thumbnail_url),
                bool(self.image_url),
                bool(self.fields),
                self.timestamp,
            ]
        )

    def to_discord_embed(
        self,
        *,
        bot: discord.Client | None = None,
        guild: discord.Guild | None = None,
    ) -> discord.Embed:
        emb = discord.Embed(
            title=self.title if self.title else None,
            url=self.title_url if (self.title and self.title_url) else None,
            description=self.description if self.description else None,
            color=self.color,
            timestamp=datetime.now(timezone.utc) if self.timestamp else None,
        )

        default_name, default_icon = _resolve_bot_author_defaults(bot, guild)
        resolved_author_name = (self.author_name.strip() if self.author_name else None) or default_name
        resolved_author_icon = (
            self.author_icon_url.strip() if self.author_icon_url else None
        ) or default_icon

        if resolved_author_name or resolved_author_icon:
            emb.set_author(
                name=resolved_author_name or "\u200b",
                url=self.author_url or None,
                icon_url=resolved_author_icon or None,
            )

        if self.thumbnail_url:
            emb.set_thumbnail(url=self.thumbnail_url)
        if self.image_url:
            emb.set_image(url=self.image_url)
        if self.footer_text or self.footer_icon_url:
            emb.set_footer(
                text=self.footer_text or "\u200b",
                icon_url=self.footer_icon_url or None,
            )
        for name, value, inline in self.fields[:25]:
            emb.add_field(name=name, value=value, inline=inline)
        return emb

    def build_panel_embeds(
        self,
        guild: discord.Guild | None,
        *,
        bot: discord.Client | None = None,
    ) -> list[discord.Embed]:
        """Return [status_panel_embed, live_preview_embed]."""
        target_label = f"{EMOJIS['inactive']} *Not selected*"
        if self.target_channel_id:
            ch = guild.get_channel(self.target_channel_id) if guild else None
            target_label = (
                f"{EMOJIS['active']} {ch.mention}"
                if ch
                else f"{EMOJIS['active']} <#{self.target_channel_id}> (`{self.target_channel_id}`)"
            )

        panel = discord.Embed(
            title=f"{EMOJIS['settings']} X Management • Embed Builder Panel",
            description=(
                f"{EMOJIS['info']} Customize your blank embed using the controls below, choose a target channel, "
                f"and click **Send Embed** at the bottom.\n\n"
                f"{EMOJIS['book']} **Title & Author:** Title, title link, and author header (defaults to bot name & avatar if blank)\n"
                f"{EMOJIS['dev_feature']} **Body & Media:** Description, hex color, thumbnail & image URLs\n"
                f"{EMOJIS['notification']} **Footer & Time:** Footer text/icon & UTC timestamp toggle\n"
                f"{EMOJIS['logs']} **Fields:** Add up to 25 inline or stacked fields"
            ),
            color=XM_RED,
            timestamp=datetime.now(timezone.utc),
        )
        panel.add_field(name=f"{EMOJIS['server']} Target Channel", value=target_label, inline=True)
        panel.add_field(name=f"{EMOJIS['dev_feature']} Color", value=f"`{self.color_hex}`", inline=True)
        panel.add_field(name=f"{EMOJIS['stats']} Fields Count", value=f"`{len(self.fields)}/25`", inline=True)
        panel.set_footer(text="X Management • Live Embed Builder")

        preview = self.to_discord_embed(bot=bot, guild=guild)
        if not self.has_any_content():
            preview.description = f"{EMOJIS['info']} *Blank Embed Preview — use the buttons below to add content.*"

        return [panel, preview]


# ---------------------------------------------------------------------------
# Modals
# ---------------------------------------------------------------------------

class TitleAuthorModal(discord.ui.Modal, title="Title & Author Settings"):
    title_input = discord.ui.TextInput(
        label="Embed Title",
        placeholder="Leave blank to clear title",
        required=False,
        max_length=256,
    )
    title_url_input = discord.ui.TextInput(
        label="Title Link URL (optional)",
        placeholder="https://example.com",
        required=False,
        max_length=500,
    )
    author_name_input = discord.ui.TextInput(
        label="Author Name (blank = bot name)",
        placeholder="Leave blank to use bot name",
        required=False,
        max_length=256,
    )
    author_url_input = discord.ui.TextInput(
        label="Author Link URL (optional)",
        placeholder="https://example.com",
        required=False,
        max_length=500,
    )
    author_icon_input = discord.ui.TextInput(
        label="Author Icon URL (blank = bot avatar)",
        placeholder="Leave blank to use bot profile picture",
        required=False,
        max_length=500,
    )

    def __init__(self, view: "EmbedBuilderView"):
        super().__init__()
        self.builder_view = view
        d = view.draft
        self.title_input.default = d.title or ""
        self.title_url_input.default = d.title_url or ""
        self.author_name_input.default = d.author_name or ""
        self.author_url_input.default = d.author_url or ""
        self.author_icon_input.default = d.author_icon_url or ""

    async def on_submit(self, interaction: discord.Interaction):
        d = self.builder_view.draft
        t_url = self.title_url_input.value.strip() or None
        a_url = self.author_url_input.value.strip() or None
        a_icon = self.author_icon_input.value.strip() or None

        if t_url and not _is_valid_url(t_url):
            await interaction.response.send_message(
                embed=_builder_notice_embed("Invalid URL", f"{EMOJIS['internet']} Title URL must start with `http://` or `https://`.", XM_RED_WARN),
                ephemeral=True,
            )
            return
        if a_url and not _is_valid_url(a_url):
            await interaction.response.send_message(
                embed=_builder_notice_embed("Invalid URL", f"{EMOJIS['internet']} Author URL must start with `http://` or `https://`.", XM_RED_WARN),
                ephemeral=True,
            )
            return
        if a_icon and not _is_valid_url(a_icon):
            await interaction.response.send_message(
                embed=_builder_notice_embed("Invalid URL", f"{EMOJIS['internet']} Author icon URL must start with `http://` or `https://`.", XM_RED_WARN),
                ephemeral=True,
            )
            return

        d.title = self.title_input.value.strip() or None
        d.title_url = t_url
        d.author_name = self.author_name_input.value.strip() or None
        d.author_url = a_url
        d.author_icon_url = a_icon
        await self.builder_view.refresh_message(interaction)


class BodyMediaModal(discord.ui.Modal, title="Body, Color & Media"):
    description_input = discord.ui.TextInput(
        label="Description",
        style=discord.TextStyle.paragraph,
        placeholder="Enter embed body text (supports Discord markdown)...",
        required=False,
        max_length=4000,
    )
    color_input = discord.ui.TextInput(
        label="Hex Color (default: #C81923)",
        placeholder="#C81923",
        required=False,
        max_length=16,
    )
    thumbnail_input = discord.ui.TextInput(
        label="Thumbnail URL (top-right small image)",
        placeholder="https://.../thumb.png",
        required=False,
        max_length=500,
    )
    image_input = discord.ui.TextInput(
        label="Main Image URL (large bottom image)",
        placeholder="https://.../banner.png",
        required=False,
        max_length=500,
    )

    def __init__(self, view: "EmbedBuilderView"):
        super().__init__()
        self.builder_view = view
        d = view.draft
        self.description_input.default = d.description or ""
        self.color_input.default = d.color_hex
        self.thumbnail_input.default = d.thumbnail_url or ""
        self.image_input.default = d.image_url or ""

    async def on_submit(self, interaction: discord.Interaction):
        d = self.builder_view.draft
        ok_color, parsed_color, hex_str = _parse_hex_color(self.color_input.value)
        if not ok_color:
            await interaction.response.send_message(
                embed=_builder_notice_embed("Invalid Hex Color", "Use a 6-digit hex code like `#C81923` or `C81923`.", XM_RED_WARN),
                ephemeral=True,
            )
            return

        thumb = self.thumbnail_input.value.strip() or None
        img = self.image_input.value.strip() or None
        if thumb and not _is_valid_url(thumb):
            await interaction.response.send_message(
                embed=_builder_notice_embed("Invalid URL", f"{EMOJIS['internet']} Thumbnail URL must start with `http://` or `https://`.", XM_RED_WARN),
                ephemeral=True,
            )
            return
        if img and not _is_valid_url(img):
            await interaction.response.send_message(
                embed=_builder_notice_embed("Invalid URL", f"{EMOJIS['internet']} Image URL must start with `http://` or `https://`.", XM_RED_WARN),
                ephemeral=True,
            )
            return

        d.description = self.description_input.value.strip() or None
        d.color = parsed_color
        d.color_hex = hex_str
        d.thumbnail_url = thumb
        d.image_url = img
        await self.builder_view.refresh_message(interaction)


class FooterTimeModal(discord.ui.Modal, title="Footer & Timestamp"):
    footer_text_input = discord.ui.TextInput(
        label="Footer Text",
        placeholder="Leave blank to clear footer text",
        required=False,
        max_length=2048,
    )
    footer_icon_input = discord.ui.TextInput(
        label="Footer Icon URL (optional)",
        placeholder="https://.../footer.png",
        required=False,
        max_length=500,
    )
    timestamp_toggle_input = discord.ui.TextInput(
        label="Include Timestamp? (yes / no)",
        placeholder="yes or no",
        required=False,
        max_length=10,
    )

    def __init__(self, view: "EmbedBuilderView"):
        super().__init__()
        self.builder_view = view
        d = view.draft
        self.footer_text_input.default = d.footer_text or ""
        self.footer_icon_input.default = d.footer_icon_url or ""
        self.timestamp_toggle_input.default = "yes" if d.timestamp else "no"

    async def on_submit(self, interaction: discord.Interaction):
        d = self.builder_view.draft
        f_icon = self.footer_icon_input.value.strip() or None
        if f_icon and not _is_valid_url(f_icon):
            await interaction.response.send_message(
                embed=_builder_notice_embed("Invalid URL", f"{EMOJIS['internet']} Footer icon URL must start with `http://` or `https://`.", XM_RED_WARN),
                ephemeral=True,
            )
            return

        ts_raw = (self.timestamp_toggle_input.value or "").strip().lower()
        if ts_raw in {"yes", "y", "true", "1", "on"}:
            d.timestamp = True
        elif ts_raw in {"no", "n", "false", "0", "off", ""}:
            d.timestamp = False
        else:
            await interaction.response.send_message(
                embed=_builder_notice_embed("Invalid Timestamp Value", "Enter `yes` or `no` for timestamp.", XM_RED_WARN),
                ephemeral=True,
            )
            return

        d.footer_text = self.footer_text_input.value.strip() or None
        d.footer_icon_url = f_icon
        await self.builder_view.refresh_message(interaction)


class AddFieldModal(discord.ui.Modal, title="Add Embed Field"):
    name_input = discord.ui.TextInput(
        label="Field Name",
        placeholder="Field title",
        required=True,
        max_length=256,
    )
    value_input = discord.ui.TextInput(
        label="Field Value",
        style=discord.TextStyle.paragraph,
        placeholder="Field content",
        required=True,
        max_length=1024,
    )
    inline_input = discord.ui.TextInput(
        label="Inline? (yes / no)",
        placeholder="yes or no",
        required=False,
        max_length=10,
    )

    def __init__(self, view: "EmbedBuilderView"):
        super().__init__()
        self.builder_view = view
        self.inline_input.default = "no"

    async def on_submit(self, interaction: discord.Interaction):
        d = self.builder_view.draft
        if len(d.fields) >= 25:
            await interaction.response.send_message(
                embed=_builder_notice_embed("Field Limit Reached", "Discord embeds support at most 25 fields.", XM_RED_WARN),
                ephemeral=True,
            )
            return

        inline_raw = (self.inline_input.value or "").strip().lower()
        is_inline = inline_raw in {"yes", "y", "true", "1", "on"}
        d.fields.append((self.name_input.value.strip(), self.value_input.value.strip(), is_inline))
        await self.builder_view.refresh_message(interaction)


class ManualChannelModal(discord.ui.Modal, title="Set Target Channel by ID / Mention"):
    channel_input = discord.ui.TextInput(
        label="Channel ID or #mention",
        placeholder="1579900596931141754 or #channel-name",
        required=True,
        max_length=100,
    )

    def __init__(self, view: "EmbedBuilderView"):
        super().__init__()
        self.builder_view = view
        if view.draft.target_channel_id:
            self.channel_input.default = str(view.draft.target_channel_id)

    async def on_submit(self, interaction: discord.Interaction):
        ids = _extract_snowflakes(self.channel_input.value)
        if not ids:
            await interaction.response.send_message(
                embed=_builder_notice_embed("Invalid Channel", "Provide a valid channel ID or `#channel` mention.", XM_RED_WARN),
                ephemeral=True,
            )
            return
        cid = ids[0]
        ch = interaction.guild.get_channel(cid) if interaction.guild else None
        if ch is None:
            try:
                ch = await interaction.client.fetch_channel(cid)
            except Exception:
                ch = None
        if not isinstance(ch, discord.abc.Messageable):
            await interaction.response.send_message(
                embed=_builder_notice_embed("Channel Not Found", f"Could not find a messageable channel with ID `{cid}`.", XM_RED_DARK),
                ephemeral=True,
            )
            return

        self.builder_view.draft.target_channel_id = ch.id
        await self.builder_view.refresh_message(interaction)


# ---------------------------------------------------------------------------
# Channel Select & Main Builder View
# ---------------------------------------------------------------------------

class TargetChannelSelect(discord.ui.Select):
    def __init__(self, guild: discord.Guild | None, selected_id: int | None):
        options: list[discord.SelectOption] = []
        if guild is not None:
            text_channels = [
                c for c in guild.text_channels
                if c.permissions_for(guild.me).send_messages
            ][:25]
            for ch in text_channels:
                options.append(
                    discord.SelectOption(
                        label=f"#{ch.name}"[:100],
                        value=str(ch.id),
                        description=f"ID: {ch.id}"[:100],
                        emoji=_btn_emoji("server"),
                        default=(ch.id == selected_id),
                    )
                )

        if not options:
            options.append(
                discord.SelectOption(
                    label="No channels available in dropdown",
                    value="none",
                    description="Use 'Channel ID' button to set manually",
                    emoji=_btn_emoji("warning"),
                )
            )

        super().__init__(
            placeholder="Choose a channel to send the embed to...",
            min_values=1,
            max_values=1,
            options=options,
            row=2,
        )

    async def callback(self, interaction: discord.Interaction):
        if self.values[0] == "none":
            await interaction.response.send_modal(ManualChannelModal(self.view))  # type: ignore[arg-type]
            return
        view: EmbedBuilderView = self.view  # type: ignore[assignment]
        view.draft.target_channel_id = int(self.values[0])
        await view.refresh_message(interaction)


class EmbedBuilderView(discord.ui.View):
    """Discohook-style interactive embed builder panel."""

    def __init__(
        self,
        author_id: int,
        guild: discord.Guild | None,
        bot: discord.Client | None = None,
    ):
        super().__init__(timeout=300)
        self.author_id = author_id
        self.guild = guild
        self.bot = bot
        self.draft = EmbedDraft()
        self._rebuild_items()

    def _rebuild_items(self) -> None:
        self.clear_items()

        # Row 0: Content editing buttons
        btn_title_author = discord.ui.Button(
            label="Title & Author",
            style=discord.ButtonStyle.secondary,
            emoji=_btn_emoji("book"),
            row=0,
        )
        btn_title_author.callback = self._on_title_author
        self.add_item(btn_title_author)

        btn_body_media = discord.ui.Button(
            label="Body & Media",
            style=discord.ButtonStyle.secondary,
            emoji=_btn_emoji("dev_feature"),
            row=0,
        )
        btn_body_media.callback = self._on_body_media
        self.add_item(btn_body_media)

        btn_footer = discord.ui.Button(
            label="Footer & Time",
            style=discord.ButtonStyle.secondary,
            emoji=_btn_emoji("notification"),
            row=0,
        )
        btn_footer.callback = self._on_footer
        self.add_item(btn_footer)

        # Row 1: Fields & utility controls
        btn_add_field = discord.ui.Button(
            label="+ Field",
            style=discord.ButtonStyle.secondary,
            emoji=_btn_emoji("logs"),
            row=1,
        )
        btn_add_field.callback = self._on_add_field
        self.add_item(btn_add_field)

        btn_clear_fields = discord.ui.Button(
            label="Clear Fields",
            style=discord.ButtonStyle.secondary,
            emoji=_btn_emoji("no"),
            row=1,
        )
        btn_clear_fields.callback = self._on_clear_fields
        self.add_item(btn_clear_fields)

        btn_channel_id = discord.ui.Button(
            label="Channel ID",
            style=discord.ButtonStyle.secondary,
            emoji=_btn_emoji("server"),
            row=1,
        )
        btn_channel_id.callback = self._on_channel_id
        self.add_item(btn_channel_id)

        btn_reset = discord.ui.Button(
            label="Reset Blank",
            style=discord.ButtonStyle.secondary,
            emoji=_btn_emoji("utility"),
            row=1,
        )
        btn_reset.callback = self._on_reset
        self.add_item(btn_reset)

        # Row 2: Channel select dropdown
        self.add_item(TargetChannelSelect(self.guild, self.draft.target_channel_id))

        # Row 3 (Bottom): Send button
        btn_send = discord.ui.Button(
            label="Send Embed",
            style=discord.ButtonStyle.danger,
            emoji=_btn_emoji("mail"),
            row=3,
        )
        btn_send.callback = self._on_send
        self.add_item(btn_send)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        uid = interaction.user.id if interaction.user else None
        if uid != self.author_id:
            await interaction.response.send_message(
                embed=_builder_notice_embed(
                    "Panel Locked to Creator",
                    f"{EMOJIS['admin']} Only the staff member who opened this embed builder panel can interact with it.",
                    XM_RED_DARK,
                ),
                ephemeral=True,
            )
            return False
        if not await is_staff_member(interaction.client, uid):  # type: ignore[arg-type]
            await interaction.response.send_message(
                embed=_builder_notice_embed(
                    "Staff Access Required",
                    f"{EMOJIS['moderator']} Only **X Management** staff members can use the embed builder.",
                    XM_RED_DARK,
                ),
                ephemeral=True,
            )
            return False
        return True

    async def refresh_message(self, interaction: discord.Interaction) -> None:
        self._rebuild_items()
        active_guild = interaction.guild or self.guild
        active_bot = interaction.client or self.bot
        embeds = self.draft.build_panel_embeds(active_guild, bot=active_bot)
        if interaction.response.is_done():
            await interaction.edit_original_response(embeds=embeds, view=self)
        else:
            await interaction.response.edit_message(embeds=embeds, view=self)

    async def _on_title_author(self, interaction: discord.Interaction):
        await interaction.response.send_modal(TitleAuthorModal(self))

    async def _on_body_media(self, interaction: discord.Interaction):
        await interaction.response.send_modal(BodyMediaModal(self))

    async def _on_footer(self, interaction: discord.Interaction):
        await interaction.response.send_modal(FooterTimeModal(self))

    async def _on_add_field(self, interaction: discord.Interaction):
        await interaction.response.send_modal(AddFieldModal(self))

    async def _on_clear_fields(self, interaction: discord.Interaction):
        self.draft.fields.clear()
        await self.refresh_message(interaction)

    async def _on_channel_id(self, interaction: discord.Interaction):
        await interaction.response.send_modal(ManualChannelModal(self))

    async def _on_reset(self, interaction: discord.Interaction):
        self.draft.reset()
        await self.refresh_message(interaction)

    async def _on_send(self, interaction: discord.Interaction):
        if not self.draft.has_any_content():
            await interaction.response.send_message(
                embed=_builder_notice_embed(
                    "Empty Embed",
                    "Add a title, description, field, or image before sending.",
                    XM_RED_WARN,
                ),
                ephemeral=True,
            )
            return

        if not self.draft.target_channel_id:
            await interaction.response.send_message(
                embed=_builder_notice_embed(
                    "No Channel Selected",
                    f"{EMOJIS['server']} Select a target channel from the dropdown (or click **Channel ID**) first.",
                    XM_RED_WARN,
                ),
                ephemeral=True,
            )
            return

        guild = interaction.guild or self.guild
        bot_client = interaction.client or self.bot
        channel: Any = guild.get_channel(self.draft.target_channel_id) if guild else None
        if channel is None:
            try:
                channel = await bot_client.fetch_channel(self.draft.target_channel_id)
            except Exception:
                channel = None

        if not isinstance(channel, discord.abc.Messageable):
            await interaction.response.send_message(
                embed=_builder_notice_embed(
                    "Send Failed",
                    f"Cannot send messages to channel ID `{self.draft.target_channel_id}`.",
                    XM_RED_DARK,
                ),
                ephemeral=True,
            )
            return

        if isinstance(channel, discord.Thread) and channel.archived:
            try:
                await channel.edit(archived=False)
            except Exception:
                pass

        outbound_embed = self.draft.to_discord_embed(bot=bot_client, guild=guild)
        try:
            await channel.send(embed=outbound_embed)
        except Exception as exc:
            await interaction.response.send_message(
                embed=_builder_notice_embed(
                    "Send Error",
                    f"Failed to send embed to {getattr(channel, 'mention', channel.id)}:\n```py\n{exc}\n```",
                    XM_RED_DARK,
                ),
                ephemeral=True,
            )
            return

        target_mention = getattr(channel, "mention", f"`{channel.id}`")
        await interaction.response.send_message(
            embed=_builder_notice_embed(
                "Embed Sent",
                f"{EMOJIS['mail']} Your embed has been dispatched to {target_mention}.",
                XM_SUCCESS,
            ),
            ephemeral=True,
        )


# ---------------------------------------------------------------------------
# Cog & Commands (/embed and !embed)
# ---------------------------------------------------------------------------

class EmbedBuilderCog(commands.Cog):
    """Discohook-style live embed builder restricted to X Management staff."""

    def __init__(self, bot: commands.Bot):
        self.bot = bot

    async def _open_builder_panel(
        self,
        *,
        user_id: int | None,
        guild: discord.Guild | None,
        send_response: Any,
        ephemeral: bool = False,
    ) -> None:
        if not await is_staff_member(self.bot, user_id):
            emb = _builder_notice_embed(
                "Staff Access Required",
                f"{EMOJIS['moderator']} Only personnel listed in the **X Management** staff registry can open the embed builder.",
                XM_RED_DARK,
            )
            if ephemeral:
                await send_response(embed=emb, ephemeral=True)
            else:
                await send_response(embed=emb)
            return

        view = EmbedBuilderView(author_id=user_id, guild=guild, bot=self.bot)  # type: ignore[arg-type]
        embeds = view.draft.build_panel_embeds(guild, bot=self.bot)
        if ephemeral:
            await send_response(embeds=embeds, view=view, ephemeral=True)
        else:
            await send_response(embeds=embeds, view=view)

    @app_commands.command(
        name="embed",
        description="Open a Discohook-style live embed builder panel (Staff Only).",
    )
    async def embed_slash(self, interaction: discord.Interaction):
        uid = interaction.user.id if interaction.user else None
        await self._open_builder_panel(
            user_id=uid,
            guild=interaction.guild,
            send_response=interaction.response.send_message,
            ephemeral=True,
        )

    @commands.command(name="embed")
    async def embed_prefix(self, ctx: commands.Context):
        """Open a Discohook-style live embed builder panel (Staff Only)."""
        uid = ctx.author.id if ctx.author else None
        await self._open_builder_panel(
            user_id=uid,
            guild=ctx.guild,
            send_response=ctx.send,
            ephemeral=False,
        )


async def setup(bot: commands.Bot):
    await bot.add_cog(EmbedBuilderCog(bot))
