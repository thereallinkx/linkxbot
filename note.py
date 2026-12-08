import discord
from discord import app_commands
from discord.ext import commands

STORAGE_CHANNEL_ID = 1579720350915235901


class Note(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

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
        async for msg in channel.history(limit=None):
            if msg.author.id == self.bot.user.id:
                lines = msg.content.splitlines()
                if lines and lines[0].strip() == header:
                    return msg
        return None

    def _format_note(self, case_number: int, content: str) -> str:
        return f"Case {case_number}\n{content}"

    async def _handle_note(
        self,
        action: str,
        case_number: int | None,
        content: str | None,
    ) -> str:
        act = action.strip().lower()
        if act not in {"create", "edit", "delete", "view"}:
            return "Invalid action. Use `create`, `edit`, `delete`, or `view`."

        channel = await self._get_storage_channel()
        if channel is None:
            return f"Could not access storage channel (`{STORAGE_CHANNEL_ID}`)."

        if case_number is None or case_number < 1:
            return "Please provide a valid positive case number."

        existing = await self._find_case_message(channel, case_number)

        if act == "create":
            if existing is not None:
                return f"`Case {case_number}` already exists. Use `edit` to update it."
            if not content or not content.strip():
                return "Please provide note content to create a case."
            formatted = self._format_note(case_number, content.strip())
            if len(formatted) > 2000:
                return "Note is too long (Discord 2000-character limit)."
            await channel.send(formatted)
            return f"Created **Case {case_number}**."

        if act == "edit":
            if existing is None:
                return f"`Case {case_number}` was not found."
            if not content or not content.strip():
                return "Please provide new content for the edit."
            formatted = self._format_note(case_number, content.strip())
            if len(formatted) > 2000:
                return "Note is too long (Discord 2000-character limit)."
            await existing.edit(content=formatted)
            return f"Updated **Case {case_number}**."

        if act == "delete":
            if existing is None:
                return f"`Case {case_number}` was not found."
            await existing.delete()
            return f"Deleted **Case {case_number}**."

        # act == "view"
        if existing is None:
            return f"`Case {case_number}` was not found."
        return existing.content

    @commands.command(name="note")
    async def note_prefix(
        self,
        ctx: commands.Context,
        action: str,
        case_number: int,
        *,
        content: str | None = None,
    ):
        """Manage persistent notes: !note <create|edit|delete|view> <casenumber> [content]"""
        result = await self._handle_note(action, case_number, content)
        await ctx.send(result)

    @note_prefix.error
    async def note_prefix_error(self, ctx: commands.Context, error):
        if isinstance(error, (commands.MissingRequiredArgument, commands.BadArgument)):
            await ctx.send("Usage: `!note <create|edit|delete|view> <casenumber> [notecontent]`")
        elif isinstance(error, commands.CheckFailure):
            return
        else:
            raise error

    @app_commands.command(name="note", description="Create, edit, delete, or view a stored case note")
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
        result = await self._handle_note(action.value, case_number, content)
        await interaction.followup.send(result, ephemeral=False)


async def setup(bot: commands.Bot):
    await bot.add_cog(Note(bot))
