from __future__ import annotations

import time
import discord
from discord import app_commands
from discord.ext import commands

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


def _format_uptime(started_at: float) -> str:
    elapsed = max(0, int(time.monotonic() - started_at))
    days, rem = divmod(elapsed, 86400)
    hours, rem = divmod(rem, 3600)
    minutes, seconds = divmod(rem, 60)

    parts: list[str] = []
    if days:
        parts.append(f"{days}d")
    if hours:
        parts.append(f"{hours}h")
    if minutes:
        parts.append(f"{minutes}m")
    parts.append(f"{seconds}s")
    return " ".join(parts)


def _latency_color(gateway_ms: float) -> discord.Color:
    if gateway_ms <= 150:
        return JUNIPER_RED
    if gateway_ms <= 350:
        return WARN_AMBER
    return ERROR_DARK


class Test(commands.Cog):
    """Formal diagnostic and connectivity check for Juniper."""

    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.started_at = time.monotonic()

    def _build_diagnostic_embed(
        self,
        *,
        requester: discord.abc.User,
        rtt_ms: float | None = None,
    ) -> discord.Embed:
        gateway_ms = round(self.bot.latency * 1000, 2)
        color = _latency_color(gateway_ms)

        bot_tag = str(self.bot.user) if self.bot.user else "Juniper"
        bot_id = self.bot.user.id if self.bot.user else 0
        loaded_exts = len(self.bot.extensions)
        loaded_cogs = len(self.bot.cogs)
        guild_count = len(self.bot.guilds)
        shard_id = self.bot.shard_id if self.bot.shard_id is not None else 0

        lines = [
            f"**Service State:** `[+] ONLINE`",
            f"**Gateway Latency:** `{gateway_ms:.2f} ms`",
        ]
        if rtt_ms is not None:
            lines.append(f"**Response RTT:** `{rtt_ms:.2f} ms`")
        lines.extend(
            [
                f"**Uptime:** `{_format_uptime(self.started_at)}`",
                f"**Shard:** `#{shard_id}` | **Guilds:** `{guild_count}`",
                f"**Modules:** `{loaded_exts}` extensions / `{loaded_cogs}` cogs",
                f"**Requester:** {requester.mention} (`{requester.id}`)",
            ]
        )

        embed = make_feedback_embed(
            "[JUNIPER] System Connectivity Report",
            "\n".join(lines),
            color=color,
        )
        embed.timestamp = discord.utils.utcnow()
        embed.set_author(name=f"{bot_tag} ({bot_id})")
        return embed

    @commands.command(name="test", aliases=["ping", "diag"])
    async def test_prefix(self, ctx: commands.Context):
        """Run a formal connectivity and latency diagnostic."""
        t0 = time.perf_counter()
        msg = await ctx.send(
            embed=make_feedback_embed(
                "[~] Juniper Diagnostic",
                "Running gateway and round-trip checks...",
                JUNIPER_RED,
            )
        )
        rtt_ms = (time.perf_counter() - t0) * 1000
        embed = self._build_diagnostic_embed(requester=ctx.author, rtt_ms=rtt_ms)
        await msg.edit(embed=embed)

    @app_commands.command(
        name="test",
        description="Run a formal online status, gateway latency, and uptime check.",
    )
    async def test_slash(self, interaction: discord.Interaction):
        """Slash diagnostic check."""
        t0 = time.perf_counter()
        await interaction.response.send_message(
            embed=make_feedback_embed(
                "[~] Juniper Diagnostic",
                "Running gateway and round-trip checks...",
                JUNIPER_RED,
            ),
            ephemeral=True,
        )
        rtt_ms = (time.perf_counter() - t0) * 1000
        embed = self._build_diagnostic_embed(requester=interaction.user, rtt_ms=rtt_ms)
        await interaction.edit_original_response(embed=embed)


async def setup(bot: commands.Bot):
    await bot.add_cog(Test(bot))
