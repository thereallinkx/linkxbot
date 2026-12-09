from __future__ import annotations

import re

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


SIMULATION_CHANNEL_ID = 1579727375866794035
SNOWFLAKE_RE = re.compile(r"(\d{15,21})")


def _parse_channel_id(raw: str | int | None) -> int | None:
    if raw is None:
        return None
    if isinstance(raw, int):
        return raw if raw > 0 else None
    match = SNOWFLAKE_RE.search(raw.strip())
    return int(match.group(1)) if match else None


class Simulate(commands.Cog):
    """X Management bidirectional channel relay and simulation bridge."""

    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.forward_channel_id: int | None = None

    def _is_owner(self, user: discord.abc.User | None) -> bool:
        return user is not None and user.id == OWNER_ID

    async def _resolve_text_channel(self, channel_id: int) -> discord.TextChannel | None:
        channel = self.bot.get_channel(channel_id)
        if channel is None:
            try:
                channel = await self.bot.fetch_channel(channel_id)
            except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                return None
        return channel if isinstance(channel, discord.TextChannel) else None

    async def _toggle_simulation(self, target_channel_id: int | None = None) -> discord.Embed:
        if self.forward_channel_id is not None:
            stopped_id = self.forward_channel_id
            self.forward_channel_id = None
            return make_embed(
                "Simulation Terminated",
                f"Closed active relay bridge linked to <#{stopped_id}> (`{stopped_id}`).",
                XM_WARNING,
            )

        if target_channel_id is None:
            return make_embed(
                "Missing Target Channel",
                "Provide a target channel ID or mention to initialize a bridge:\n`!simulate <channel_id>`",
                XM_WARNING,
            )

        if target_channel_id == SIMULATION_CHANNEL_ID:
            return make_embed(
                "Invalid Target Channel",
                "Target channel cannot be identical to the primary simulation channel.",
                XM_ERROR,
            )

        sim_channel = await self._resolve_text_channel(SIMULATION_CHANNEL_ID)
        if sim_channel is None:
            return make_embed(
                "Channel Inaccessible",
                f"Unable to access simulation channel `{SIMULATION_CHANNEL_ID}`.",
                XM_ERROR,
            )

        dest_channel = await self._resolve_text_channel(target_channel_id)
        if dest_channel is None:
            return make_embed(
                "Channel Inaccessible",
                f"Unable to access target channel `{target_channel_id}`.",
                XM_ERROR,
            )

        self.forward_channel_id = dest_channel.id
        return make_embed(
            "Simulation Active",
            (
                f"Bidirectional relay established between <#{SIMULATION_CHANNEL_ID}> and "
                f"**#{dest_channel.name}** (`{dest_channel.id}`).\n\n"
                "*Run `!simulate` or `/simulate` again to terminate the bridge.*"
            ),
            XM_SUCCESS,
        )

    def _build_relay_embed(
        self,
        description: str,
        *,
        color: discord.Color,
        footer: str | None = None,
        image_url: str | None = None,
    ) -> discord.Embed:
        embed = discord.Embed(
            description=description[:4096],
            color=color,
        )
        if footer:
            embed.set_footer(text=footer[:2048])
        if image_url:
            embed.set_image(url=image_url)
        return embed

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        if message.author.bot:
            return
        if self.forward_channel_id is None:
            return

        # Respect module lock state from main.py
        if await is_module_locked(self.bot, "simulate"):
            return

        # 1. Messages in SIMULATION_CHANNEL_ID -> forwarded TO self.forward_channel_id
        if message.channel.id == SIMULATION_CHANNEL_ID:
            prefix = self.bot.command_prefix
            if isinstance(prefix, str) and message.content.startswith(prefix):
                return

            dest = await self._resolve_text_channel(self.forward_channel_id)
            if dest is None:
                return

            raw_content = message.content.strip()
            attachment_urls = [att.url for att in message.attachments]
            first_image = (
                message.attachments[0].url
                if message.attachments
                and message.attachments[0].content_type
                and message.attachments[0].content_type.startswith("image/")
                else None
            )

            if message.author.id == OWNER_ID:
                # Owner messages transmit cleanly without author attribution
                body = raw_content or ""
                if attachment_urls:
                    extra = "\n".join(attachment_urls)
                    body = f"{body}\n{extra}".strip()
                if not body:
                    return
                embed = self._build_relay_embed(
                    body,
                    color=XM_PRIMARY,
                    image_url=first_image,
                )
            else:
                content = raw_content or "*[Attachment / Embed]*"
                speaker = message.author.display_name
                ch_name = getattr(message.channel, "name", str(message.channel.id))
                body = f"**{speaker}** (`#{ch_name}`): {content}"
                if attachment_urls:
                    body += "\n" + "\n".join(attachment_urls)
                embed = self._build_relay_embed(
                    body,
                    color=XM_NEUTRAL,
                    footer=f"X Management Relay • #{ch_name}",
                    image_url=first_image,
                )

            await dest.send(embed=embed)
            return

        # 2. Messages in self.forward_channel_id -> relayed BACK into SIMULATION_CHANNEL_ID
        if message.channel.id == self.forward_channel_id:
            sim = await self._resolve_text_channel(SIMULATION_CHANNEL_ID)
            if sim is None:
                return

            content = message.content.strip() or "*[Attachment / Embed]*"
            speaker = message.author.display_name
            ch_name = getattr(message.channel, "name", str(message.channel.id))
            body = f"**{speaker}** in `#{ch_name}`:\n{content}"

            attachment_urls = [att.url for att in message.attachments]
            if attachment_urls:
                body += "\n" + "\n".join(attachment_urls)

            first_image = (
                message.attachments[0].url
                if message.attachments
                and message.attachments[0].content_type
                and message.attachments[0].content_type.startswith("image/")
                else None
            )

            embed = self._build_relay_embed(
                body,
                color=XM_NEUTRAL,
                footer=f"X Management Inbound • #{ch_name}",
                image_url=first_image,
            )
            await sim.send(embed=embed)

    @commands.command(name="simulate")
    async def simulate_prefix(self, ctx: commands.Context, target_channel: str | None = None):
        """Start or stop simulation with a target channel ID: !simulate <channel_id>"""
        if not self._is_owner(ctx.author):
            await ctx.send(
                embed=make_embed("Access Denied", f"This command is restricted to `{OWNER_ID}`.", XM_ERROR)
            )
            return

        parsed_id: int | None = None
        if target_channel is not None:
            parsed_id = _parse_channel_id(target_channel)
            if parsed_id is None:
                await ctx.send(
                    embed=make_embed(
                        "Invalid Channel",
                        "Provide a valid channel ID or mention. Usage: `!simulate <channel_id>`",
                        XM_WARNING,
                    )
                )
                return

        result_embed = await self._toggle_simulation(parsed_id)
        await ctx.send(embed=result_embed)

    @app_commands.command(name="simulate", description="Start or stop an X Management channel relay bridge (Owner Only).")
    @app_commands.describe(channel_id="Target channel ID or mention to bridge with (omit to stop)")
    async def simulate_slash(self, interaction: discord.Interaction, channel_id: str | None = None):
        if not self._is_owner(interaction.user):
            await interaction.response.send_message(
                embed=make_embed("Access Denied", f"This command is restricted to `{OWNER_ID}`.", XM_ERROR),
                ephemeral=True,
            )
            return

        parsed_id: int | None = None
        if channel_id is not None:
            parsed_id = _parse_channel_id(channel_id)
            if parsed_id is None:
                await interaction.response.send_message(
                    embed=make_embed(
                        "Invalid Channel",
                        "Provide a valid numeric channel ID or channel mention.",
                        XM_WARNING,
                    ),
                    ephemeral=True,
                )
                return

        result_embed = await self._toggle_simulation(parsed_id)
        await interaction.response.send_message(embed=result_embed, ephemeral=True)


async def setup(bot: commands.Bot):
    await bot.add_cog(Simulate(bot))
