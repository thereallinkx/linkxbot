from __future__ import annotations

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


STORAGE_CHANNEL_ID = 1579720350915235901


class Note(commands.Cog):
    """X Management case note registry backed by Discord channel history."""

    def __init__(self, bot: commands.Bot):
        self.bot = bot

    def _is_owner(self, user: discord.abc.User | None) -> bool:
        return user is not None and user.id == OWNER_ID

    async def _get_storage_channel(self) -> discord.TextChannel | None:
        channel = self.bot.get_channel(STORAGE_CHANNEL_ID)
        if channel is None:
            try:
                channel = await self.bot.fetch_channel(STORAGE_CHANNEL_ID)
            except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                return None
        return channel if isinstance(channel, discord.TextChannel) else None

    async def _find_case_message(
        self, channel: discord.TextChannel, case_number: int
    ) -> discord.Message | None:
        header = f"Case {case_number}"
        bot_id = self.bot.user.id if self.bot.user else None
        async for msg in channel.history(limit=None):
            if bot_id is not None and msg.author.id != bot_id:
                continue
            lines = msg.content.splitlines()
            if lines and lines[0].strip() == header:
                return msg
        return None

    def _format_note(self, case_number: int, content: str) -> str:
        return f"Case {case_number}\n{content}"

    async def _handle_note(
        self,
        *,
        actor: discord.abc.User,
        action: str,
        case_number: int | None,
        content: str | None,
    ) -> discord.Embed:
        act = action.strip().lower()
        if act not in {"create", "edit", "delete", "view"}:
            return make_embed(
                "Invalid Action",
                "Unsupported action specified. Use `create`, `edit`, `delete`, or `view`.",
                XM_WARNING,
            )

        if act != "view" and not self._is_owner(actor):
            return make_embed(
                "Access Denied",
                f"Only `{OWNER_ID}` can create, edit, or delete **X Management** case notes.",
                XM_ERROR,
            )

        if actor.id != OWNER_ID and await is_module_locked(self.bot, "note"):
            return make_embed(
                "Module Locked",
                "The **`Note`** module is currently locked by **X Management**.",
                XM_WARNING,
            )

        channel = await self._get_storage_channel()
        if channel is None:
            return make_embed(
                "Storage Inaccessible",
                f"Unable to access case storage channel (`{STORAGE_CHANNEL_ID}`).",
                XM_ERROR,
            )

        if case_number is None or case_number < 1:
            return make_embed(
                "Invalid Case Number",
                "Provide a valid positive integer for the case number.",
                XM_WARNING,
            )

        existing = await self._find_case_message(channel, case_number)

        if act == "create":
            if existing is not None:
                return make_embed(
                    "Case Already Exists",
                    f"**Case #{case_number}** is already recorded. Use `edit` to update its contents.",
                    XM_WARNING,
                )
            if not content or not content.strip():
                return make_embed(
                    "Missing Content",
                    "Provide note content when creating a case record.",
                    XM_WARNING,
                )
            cleaned_body = content.strip()
            formatted = self._format_note(case_number, cleaned_body)
            if len(formatted) > 2000:
                return make_embed(
                    "Content Too Long",
                    "Case note exceeds Discord's 2,000-character message limit.",
                    XM_ERROR,
                )
            await channel.send(formatted)
            return make_embed(
                "Case Record Created",
                cleaned_body[:3800],
                XM_SUCCESS,
                fields=[
                    ("Case ID", f"`Case {case_number}`", True),
                    ("Storage", f"<#{STORAGE_CHANNEL_ID}>", True),
                ],
            )

        if act == "edit":
            if existing is None:
                return make_embed(
                    "Case Not Found",
                    f"**Case #{case_number}** was not found in the registry.",
                    XM_ERROR,
                )
            if not content or not content.strip():
                return make_embed(
                    "Missing Content",
                    "Provide updated note content to edit this case record.",
                    XM_WARNING,
                )
            cleaned_body = content.strip()
            formatted = self._format_note(case_number, cleaned_body)
            if len(formatted) > 2000:
                return make_embed(
                    "Content Too Long",
                    "Updated note exceeds Discord's 2,000-character message limit.",
                    XM_ERROR,
                )
            await existing.edit(content=formatted)
            return make_embed(
                "Case Record Updated",
                cleaned_body[:3800],
                XM_SUCCESS,
                fields=[
                    ("Case ID", f"`Case {case_number}`", True),
                    ("Storage", f"<#{STORAGE_CHANNEL_ID}>", True),
                ],
            )

        if act == "delete":
            if existing is None:
                return make_embed(
                    "Case Not Found",
                    f"**Case #{case_number}** was not found in the registry.",
                    XM_ERROR,
                )
            await existing.delete()
            return make_embed(
                "Case Record Deleted",
                f"Removed **Case #{case_number}** from <#{STORAGE_CHANNEL_ID}>.",
                XM_WARNING,
            )

        # act == "view"
        if existing is None:
            return make_embed(
                "Case Not Found",
                f"**Case #{case_number}** was not found in the registry.",
                XM_ERROR,
            )
        lines = existing.content.splitlines()
        body = "\n".join(lines[1:]).strip() if len(lines) > 1 else "*[No note body recorded]*"
        return make_embed(
            f"X Management • Case #{case_number}",
            body[:4000],
            XM_NEUTRAL,
            fields=[("Registry Channel", f"<#{STORAGE_CHANNEL_ID}>", True)],
        )

    @commands.command(name="note")
    async def note_prefix(
        self,
        ctx: commands.Context,
        action: str,
        case_number: int,
        *,
        content: str | None = None,
    ):
        """Manage X Management case notes: !note <create|edit|delete|view> <case_number> [content]"""
        embed = await self._handle_note(
            actor=ctx.author,
            action=action,
            case_number=case_number,
            content=content,
        )
        await ctx.send(embed=embed)

    @note_prefix.error
    async def note_prefix_error(self, ctx: commands.Context, error):
        if isinstance(error, (commands.MissingRequiredArgument, commands.BadArgument)):
            await ctx.send(
                embed=make_embed(
                    "Invalid Syntax",
                    "Usage: `!note <create|edit|delete|view> <case_number> [content]`",
                    XM_WARNING,
                )
            )
        elif isinstance(error, commands.CheckFailure):
            return
        else:
            raise error

    @app_commands.command(name="note", description="Create, edit, delete, or view an X Management case note.")
    @app_commands.describe(
        action="Action to perform",
        case_number="Case number",
        content="Note content (required for create/edit)",
    )
    @app_commands.choices(
        action=[
            app_commands.Choice(name="create", value="create"),
            app_commands.Choice(name="edit", value="edit"),
            app_commands.Choice(name="delete", value="delete"),
            app_commands.Choice(name="view", value="view"),
        ]
    )
    async def note_slash(
        self,
        interaction: discord.Interaction,
        action: app_commands.Choice[str],
        case_number: int,
        content: str | None = None,
    ):
        await interaction.response.defer(ephemeral=False)
        embed = await self._handle_note(
            actor=interaction.user,
            action=action.value,
            case_number=case_number,
            content=content,
        )
        await interaction.followup.send(embed=embed, ephemeral=False)


async def setup(bot: commands.Bot):
    await bot.add_cog(Note(bot))
