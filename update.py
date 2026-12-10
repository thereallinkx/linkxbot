import re
import discord
from discord import app_commands
from discord.ext import commands

# Match X Management's Formal Crimson palette & Owner ID from main.py
OWNER_ID = 1192929013669298319
XM_PRIMARY = discord.Color.from_rgb(200, 25, 35)   # Formal Crimson
XM_SUCCESS = discord.Color.from_rgb(34, 139, 87)   # Formal Emerald
XM_WARNING = discord.Color.from_rgb(218, 165, 32)  # Formal Gold
XM_ERROR = discord.Color.from_rgb(136, 18, 24)     # Deep Crimson


def _is_owner(user_id: int | None) -> bool:
    return user_id == OWNER_ID


def _parse_channel_ids(raw_channels: str) -> tuple[list[int], list[str]]:
    """
    Parse hyphen-separated channel IDs (e.g. '123456789012345678-987654321098765432').
    Also strips <#...> mention wrappers if pasted.
    """
    valid_ids: list[int] = []
    invalid_tokens: list[str] = []
    seen: set[int] = set()

    for part in raw_channels.split("-"):
        cleaned = part.strip().removeprefix("<#").removesuffix(">").strip()
        if not cleaned:
            continue
        if cleaned.isdigit() and 17 <= len(cleaned) <= 20:
            cid = int(cleaned)
            if cid not in seen:
                seen.add(cid)
                valid_ids.append(cid)
        else:
            invalid_tokens.append(part.strip())

    return valid_ids, invalid_tokens


def _build_announcement_embed(
    content: str,
    author: discord.abc.User,
    title: str = "Official Announcement",
) -> discord.Embed:
    """Create the official red X Management announcement embed."""
    embed = discord.Embed(
        title=f"📢 {title}",
        description=content.strip(),
        color=XM_PRIMARY,
        timestamp=discord.utils.utcnow(),
    )
    embed.set_author(
        name="X Management • Official Broadcast",
        icon_url=author.display_avatar.url if author.display_avatar else None,
    )
    embed.set_footer(text=f"Issued by {author.display_name} • X Management")
    return embed


def _build_status_embed(
    title: str,
    description: str,
    color: discord.Color,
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


class UpdateModal(discord.ui.Modal, title="Send Official Announcement"):
    """Modal opened by /update so you can write multi-line announcements cleanly."""

    announcement_title = discord.ui.TextInput(
        label="Announcement Title",
        placeholder="Official Announcement",
        default="Official Announcement",
        max_length=120,
        required=True,
    )
    announcement_body = discord.ui.TextInput(
        label="Announcement Content",
        style=discord.TextStyle.paragraph,
        placeholder="Write your announcement message here (supports Discord Markdown)...",
        max_length=4000,
        required=True,
    )

    def __init__(self, cog: "Update", channel_ids: list[int], invalid_tokens: list[str]):
        super().__init__()
        self.cog = cog
        self.channel_ids = channel_ids
        self.invalid_tokens = invalid_tokens

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)
        summary_embed = await self.cog.dispatch_announcement(
            channel_ids=self.channel_ids,
            invalid_tokens=self.invalid_tokens,
            content=str(self.announcement_body.value),
            author=interaction.user,
            title=str(self.announcement_title.value).strip() or "Official Announcement",
        )
        await interaction.followup.send(embed=summary_embed, ephemeral=True)


class Update(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    async def dispatch_announcement(
        self,
        channel_ids: list[int],
        invalid_tokens: list[str],
        content: str,
        author: discord.abc.User,
        title: str = "Official Announcement",
    ) -> discord.Embed:
        announcement_embed = _build_announcement_embed(content, author, title=title)

        sent_channels: list[str] = []
        failed_channels: list[str] = []

        for cid in channel_ids:
            channel = self.bot.get_channel(cid)
            if channel is None:
                try:
                    channel = await self.bot.fetch_channel(cid)
                except (discord.NotFound, discord.Forbidden, discord.HTTPException) as e:
                    failed_channels.append(f"`{cid}` — {type(e).__name__}")
                    continue

            if not isinstance(channel, discord.abc.Messageable):
                failed_channels.append(f"`{cid}` — Not a text-capable channel")
                continue

            try:
                await channel.send(embed=announcement_embed)
                guild_tag = f" ({channel.guild.name})" if getattr(channel, "guild", None) else ""
                sent_channels.append(f"<#{cid}>{guild_tag}")
            except (discord.Forbidden, discord.HTTPException) as e:
                failed_channels.append(f"<#{cid}> (`{cid}`) — {type(e).__name__}")

        fields: list[tuple[str, str, bool]] = []
        if sent_channels:
            fields.append((f"Delivered ({len(sent_channels)})", "\n".join(sent_channels), False))
        if failed_channels:
            fields.append((f"Failed ({len(failed_channels)})", "\n".join(failed_channels), False))
        if invalid_tokens:
            fields.append(
                ("Ignored Invalid IDs", ", ".join(f"`{t}`" for t in invalid_tokens), False)
            )

        if sent_channels and not failed_channels:
            return _build_status_embed(
                "Announcement Dispatched",
                f"Official update broadcast to **{len(sent_channels)}** channel(s).",
                XM_SUCCESS,
                fields=fields,
            )
        if sent_channels:
            return _build_status_embed(
                "Announcement Partially Dispatched",
                f"Delivered to **{len(sent_channels)}** channel(s), with **{len(failed_channels)}** failure(s).",
                XM_WARNING,
                fields=fields,
            )
        return _build_status_embed(
            "Announcement Failed",
            "Unable to deliver the announcement to any of the specified channels.",
            XM_ERROR,
            fields=fields,
        )

    # -----------------------------------------------------------------------
    # Prefix Variant: !update <id>-<id>\n<content>
    # -----------------------------------------------------------------------

    @commands.command(name="update")
    async def update_prefix(self, ctx: commands.Context, *, raw_input: str | None = None):
        """Send an official red embed announcement to one or more channels."""
        if not _is_owner(ctx.author.id if ctx.author else None):
            await ctx.send(
                embed=_build_status_embed(
                    "Access Denied",
                    f"This command is restricted to `{OWNER_ID}`.",
                    XM_ERROR,
                )
            )
            return

        if not raw_input:
            await ctx.send(
                embed=_build_status_embed(
                    "Missing Parameters",
                    (
                        "**Usage:**\n"
                        "```\n"
                        "!update <channel_id>-<channel_id>\n"
                        "<announcement content>\n"
                        "```"
                    ),
                    XM_WARNING,
                )
            )
            return

        # Split first whitespace/newline boundary so both newline and space work:
        # !update 123-456\nMessage here  OR  !update 123-456 Message here
        match = re.match(r"^\s*([^\s]+)\s+(.+)$", raw_input, flags=re.DOTALL)
        if not match:
            await ctx.send(
                embed=_build_status_embed(
                    "Missing Announcement Content",
                    (
                        "Provide the announcement message on a new line after the channel ID(s).\n"
                        "**Example:**\n"
                        "```\n"
                        "!update 123456789012345678-987654321098765432\n"
                        "System maintenance begins at 8:00 PM EST.\n"
                        "```"
                    ),
                    XM_WARNING,
                )
            )
            return

        raw_channels, content = match.group(1), match.group(2)
        channel_ids, invalid_tokens = _parse_channel_ids(raw_channels)

        if not channel_ids:
            await ctx.send(
                embed=_build_status_embed(
                    "Invalid Channel ID(s)",
                    "No valid 17–20 digit Discord Channel IDs were detected.\n**Format:** `!update <id>-<id>`",
                    XM_ERROR,
                )
            )
            return

        summary_embed = await self.dispatch_announcement(
            channel_ids=channel_ids,
            invalid_tokens=invalid_tokens,
            content=content,
            author=ctx.author,
        )
        await ctx.send(embed=summary_embed)

    # -----------------------------------------------------------------------
    # Slash Variant: /update
    # -----------------------------------------------------------------------

    @app_commands.command(
        name="update",
        description="Send an official red embed announcement to one or more channels (Owner Only).",
    )
    @app_commands.describe(
        channels="Channel ID(s) separated by hyphens (e.g. 123456789012345678-987654321098765432)",
        content="Optional inline text (leave blank to open a multi-line text box)",
        title="Optional custom embed title (defaults to Official Announcement)",
    )
    async def update_slash(
        self,
        interaction: discord.Interaction,
        channels: str,
        content: str | None = None,
        title: str | None = None,
    ):
        user_id = interaction.user.id if interaction.user else None
        if not _is_owner(user_id):
            await interaction.response.send_message(
                embed=_build_status_embed(
                    "Access Denied",
                    f"This command is restricted to `{OWNER_ID}`.",
                    XM_ERROR,
                ),
                ephemeral=True,
            )
            return

        channel_ids, invalid_tokens = _parse_channel_ids(channels)
        if not channel_ids:
            await interaction.response.send_message(
                embed=_build_status_embed(
                    "Invalid Channel ID(s)",
                    "Provide one or more 17–20 digit Channel IDs separated by `-`.",
                    XM_ERROR,
                ),
                ephemeral=True,
            )
            return

        # If content wasn't typed inline, open a multi-line modal for clean formatting
        if not content or not content.strip():
            await interaction.response.send_modal(
                UpdateModal(self, channel_ids=channel_ids, invalid_tokens=invalid_tokens)
            )
            return

        await interaction.response.defer(ephemeral=True)
        summary_embed = await self.dispatch_announcement(
            channel_ids=channel_ids,
            invalid_tokens=invalid_tokens,
            content=content,
            author=interaction.user,
            title=(title or "").strip() or "Official Announcement",
        )
        await interaction.followup.send(embed=summary_embed, ephemeral=True)


async def setup(bot: commands.Bot):
    await bot.add_cog(Update(bot))
