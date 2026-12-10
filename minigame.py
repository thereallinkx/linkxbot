from __future__ import annotations

import random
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
        _format_module_display_name,
        _get_interaction_user_id,
        _is_owner_id,
        is_module_locked,
        is_server_approved,
        make_embed,
    )
except ImportError:
    OWNER_ID = 1192929013669298319
    XM_PRIMARY = discord.Color.from_rgb(200, 25, 35)
    XM_SUCCESS = discord.Color.from_rgb(34, 139, 87)
    XM_WARNING = discord.Color.from_rgb(218, 165, 32)
    XM_ERROR = discord.Color.from_rgb(136, 18, 24)

    def _format_module_display_name(mod_name: str) -> str:
        return mod_name.replace("_", " ").title()

    def _get_interaction_user_id(interaction: discord.Interaction) -> int | None:
        return interaction.user.id if interaction.user else None

    def _is_owner_id(user_id: int | None) -> bool:
        return user_id == OWNER_ID

    async def is_module_locked(target_bot: commands.Bot, mod_name: str) -> bool:
        return False

    async def is_server_approved(target_bot: commands.Bot, guild_id: int) -> bool:
        return True

    def make_embed(
        title: str,
        description: str,
        color: discord.Color = XM_PRIMARY,
        fields: list[tuple[str, str, bool]] | None = None,
    ) -> discord.Embed:
        emb = discord.Embed(
            title=title,
            description=description,
            color=color,
            timestamp=discord.utils.utcnow(),
        )
        if fields:
            for name, value, inline in fields:
                emb.add_field(name=name, value=value, inline=inline)
        emb.set_footer(text="X Management • Minigames")
        return emb

try:
    import chess as pychess  # type: ignore

    HAS_PYCHESS = True
except ImportError:
    pychess = None  # type: ignore
    HAS_PYCHESS = False


MODULE_KEY = "minigame"
GAME_KEYS = [
    "rps",
    "chess",
    "blackjack",
    "coinflip",
    "connect4",
    "connect6",
    "connect8",
    "tictactoe",
    "battleship",
    "dice",
    "numberguess",
]
TWO_PLAYER_ONLY_GAMES = {
    "rps",
    "chess",
    "connect4",
    "connect6",
    "connect8",
    "tictactoe",
    "battleship",
}


def _game_title(game: str) -> str:
    return {
        "rps": "Rock Paper Scissors",
        "chess": "Chess",
        "blackjack": "Blackjack",
        "coinflip": "Coinflip",
        "connect4": "Connect 4 (6×7)",
        "connect6": "Connect 6 (9×10 Large)",
        "connect8": "Connect 8 (11×14 MEGA)",
        "tictactoe": "Tic-Tac-Toe",
        "battleship": "Battleship (6×6)",
        "dice": "High-Low Dice (2d6)",
        "numberguess": "Number Guess (1–100)",
    }.get(game.lower(), game.title())


def _normalize_game_key(raw: str | None) -> str | None:
    if not raw:
        return None
    key = raw.strip().lower()
    aliases = {
        "rockpaperscissors": "rps",
        "rock-paper-scissors": "rps",
        "ttt": "tictactoe",
        "tic-tac-toe": "tictactoe",
        "c4": "connect4",
        "connect-4": "connect4",
        "c6": "connect6",
        "connect-6": "connect6",
        "c8": "connect8",
        "connect-8": "connect8",
        "mega": "connect8",
        "bj": "blackjack",
        "21": "blackjack",
        "cf": "coinflip",
        "flip": "coinflip",
        "bs": "battleship",
        "ships": "battleship",
        "highlow": "dice",
        "roll": "dice",
        "ng": "numberguess",
        "guess": "numberguess",
    }
    key = aliases.get(key, key)
    return key if key in GAME_KEYS else None


async def _can_use_minigames(
    bot: commands.Bot, user_id: int | None, guild_id: int | None
) -> tuple[bool, str | None]:
    if _is_owner_id(user_id):
        return True, None
    if await is_module_locked(bot, MODULE_KEY):
        return False, f"The **`{_format_module_display_name(MODULE_KEY)}`** module is currently locked."
    if guild_id is None or await is_server_approved(bot, guild_id):
        return True, None
    # Permits external / user-installed usage in other servers when module is unlocked
    return True, None


async def _prefix_minigame_check(ctx: commands.Context) -> bool:
    allowed, reason = await _can_use_minigames(
        ctx.bot,
        ctx.author.id if ctx.author else None,
        ctx.guild.id if ctx.guild else None,
    )
    if not allowed and reason:
        await ctx.send(embed=make_embed("Minigames Unavailable", reason, XM_WARNING))
    return allowed


async def _safe_send_ephemeral(interaction: discord.Interaction, content: str) -> None:
    try:
        if interaction.response.is_done():
            await interaction.followup.send(content, ephemeral=True)
        else:
            await interaction.response.send_message(content, ephemeral=True)
    except discord.HTTPException:
        pass


class BaseMinigameView(discord.ui.View):
    """Base view with clean timeout handling and rematch / lobby controls."""

    def __init__(self, p1: discord.abc.User, p2: discord.abc.User | None, game_key: str, timeout: float = 300):
        super().__init__(timeout=timeout)
        self.p1 = p1
        self.p2 = p2
        self.game_key = game_key
        self.message: discord.Message | None = None

    def _disable_all_game_buttons(self):
        for child in self.children:
            if isinstance(child, discord.ui.Button) and child.custom_id not in {"mg_rematch", "mg_back_lobby"}:
                child.disabled = True

    def _attach_postgame_buttons(self, row: int = 4):
        self._disable_all_game_buttons()
        rematch_btn = discord.ui.Button(
            label="Play Again",
            emoji="🔁",
            style=discord.ButtonStyle.success,
            custom_id="mg_rematch",
            row=row,
        )
        rematch_btn.callback = self._on_rematch
        self.add_item(rematch_btn)

        lobby_btn = discord.ui.Button(
            label="Game Menu",
            emoji="🎮",
            style=discord.ButtonStyle.secondary,
            custom_id="mg_back_lobby",
            row=row,
        )
        lobby_btn.callback = self._on_back_to_lobby
        self.add_item(lobby_btn)

    async def _on_rematch(self, interaction: discord.Interaction):
        allowed = {self.p1.id} | ({self.p2.id} if self.p2 else set())
        if interaction.user.id not in allowed:
            await _safe_send_ephemeral(interaction, "Only players from this match can start a rematch.")
            return
        self.stop()
        await _launch_game_on_message(interaction, self.p1, self.p2, self.game_key)

    async def _on_back_to_lobby(self, interaction: discord.Interaction):
        if interaction.user.id != self.p1.id:
            await _safe_send_ephemeral(interaction, f"Only Player 1 ({self.p1.mention}) can return to the game menu.")
            return
        self.stop()
        lobby = MinigameLobbyView(p1=self.p1, p2=self.p2)
        await interaction.response.edit_message(embed=lobby.build_embed(), view=lobby)
        lobby.message = interaction.message

    async def on_timeout(self):
        for child in self.children:
            if isinstance(child, (discord.ui.Button, discord.ui.Select)):
                child.disabled = True
        if self.message is not None:
            try:
                await self.message.edit(view=self)
            except discord.HTTPException:
                pass


# ---------------------------------------------------------------------------
# 1. Rock Paper Scissors (Concrete P1 -> P2 Turn Flow)
# ---------------------------------------------------------------------------

RPS_MOVES = {
    "rock": "🪨 Rock",
    "paper": "📄 Paper",
    "scissors": "✂️ Scissors",
}
RPS_BEATS = {
    "rock": "scissors",
    "paper": "rock",
    "scissors": "paper",
}


class RPSPrivateChoiceView(discord.ui.View):
    def __init__(self, match: "RPSMatchView", player: discord.abc.User, is_p1: bool):
        super().__init__(timeout=120)
        self.match = match
        self.player = player
        self.is_p1 = is_p1

    async def _pick(self, interaction: discord.Interaction, move: str):
        if interaction.user.id != self.player.id:
            await _safe_send_ephemeral(interaction, "This move selection belongs to another player.")
            return

        if self.match.phase == "done":
            await _safe_send_ephemeral(interaction, "This match has already ended.")
            return

        if self.is_p1:
            if self.match.phase != "p1_turn":
                await _safe_send_ephemeral(interaction, "You have already locked in your choice.")
                return
            self.match.p1_move = move
            self.match.phase = "p2_turn"
            await interaction.response.send_message(
                f"You chose **{RPS_MOVES[move]}**. It is now {self.match.p2.mention}'s turn.",
                ephemeral=True,
            )
        else:
            if self.match.phase != "p2_turn":
                await _safe_send_ephemeral(interaction, "Wait for Player 1 to finish their turn first.")
                return
            self.match.p2_move = move
            self.match.phase = "done"
            await interaction.response.send_message(
                f"You chose **{RPS_MOVES[move]}**. Final result posted!",
                ephemeral=True,
            )

        for child in self.children:
            if isinstance(child, discord.ui.Button):
                child.disabled = True
        self.stop()
        await self.match.refresh_message()

    @discord.ui.button(label="Rock", emoji="🪨", style=discord.ButtonStyle.secondary)
    async def pick_rock(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._pick(interaction, "rock")

    @discord.ui.button(label="Paper", emoji="📄", style=discord.ButtonStyle.secondary)
    async def pick_paper(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._pick(interaction, "paper")

    @discord.ui.button(label="Scissors", emoji="✂️", style=discord.ButtonStyle.secondary)
    async def pick_scissors(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._pick(interaction, "scissors")


class RPSMatchView(BaseMinigameView):
    def __init__(self, p1: discord.abc.User, p2: discord.abc.User):
        super().__init__(p1, p2, "rps", timeout=300)
        self.p2: discord.abc.User = p2
        self.p1_move: str | None = None
        self.p2_move: str | None = None
        self.phase: Literal["p1_turn", "p2_turn", "done"] = "p1_turn"

    def build_embed(self) -> discord.Embed:
        rules_line = "*Rules: Player 1 picks secretly first, then Player 2 takes their turn.*"
        if self.phase == "p1_turn":
            return make_embed(
                "🪨📄✂️ Rock Paper Scissors — Player 1's Turn",
                f"**Player 1:** {self.p1.mention} *(Turn active)*\n"
                f"**Player 2:** {self.p2.mention} *(Waiting for P1)*\n\n"
                f"Click **Choose Move** to lock in your pick secretly.\n{rules_line}",
                XM_PRIMARY,
            )
        if self.phase == "p2_turn":
            return make_embed(
                "🪨📄✂️ Rock Paper Scissors — Player 2's Turn",
                f"**Player 1:** {self.p1.mention} *(Locked in ✅)*\n"
                f"**Player 2:** {self.p2.mention} *(Turn active)*\n\n"
                f"{self.p2.mention}, click **Choose Move** to pick secretly.\n{rules_line}",
                XM_WARNING,
            )

        assert self.p1_move and self.p2_move
        m1 = RPS_MOVES[self.p1_move]
        m2 = RPS_MOVES[self.p2_move]
        if self.p1_move == self.p2_move:
            result = f"🤝 **Draw!** Both players selected {m1}."
            color = XM_WARNING
        elif RPS_BEATS[self.p1_move] == self.p2_move:
            result = f"🏆 **{self.p1.mention} wins!** {m1} beats {m2}."
            color = XM_SUCCESS
        else:
            result = f"🏆 **{self.p2.mention} wins!** {m2} beats {m1}."
            color = XM_SUCCESS

        return make_embed(
            "🪨📄✂️ Rock Paper Scissors — Match Complete",
            f"**{self.p1.display_name}:** {m1}\n"
            f"**{self.p2.display_name}:** {m2}\n\n"
            f"{result}",
            color,
        )

    async def refresh_message(self):
        if self.message is None:
            return
        if self.phase == "done":
            self._attach_postgame_buttons(row=1)
        try:
            await self.message.edit(embed=self.build_embed(), view=self)
        except discord.HTTPException:
            pass

    @discord.ui.button(label="Choose Move", style=discord.ButtonStyle.primary, row=0)
    async def choose_move_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        uid = interaction.user.id
        if self.phase == "p1_turn":
            if uid != self.p1.id:
                await _safe_send_ephemeral(interaction, f"It is {self.p1.mention}'s turn first.")
                return
            await interaction.response.send_message(
                "Select your move (only visible to you):",
                view=RPSPrivateChoiceView(self, self.p1, is_p1=True),
                ephemeral=True,
            )
        elif self.phase == "p2_turn":
            if uid != self.p2.id:
                await _safe_send_ephemeral(interaction, f"It is {self.p2.mention}'s turn now.")
                return
            await interaction.response.send_message(
                "Select your move (only visible to you):",
                view=RPSPrivateChoiceView(self, self.p2, is_p1=False),
                ephemeral=True,
            )
        else:
            await _safe_send_ephemeral(interaction, "This match is finished.")


# ---------------------------------------------------------------------------
# 2. Coinflip (Concrete Call & Flip Rules)
# ---------------------------------------------------------------------------

class CoinflipView(BaseMinigameView):
    def __init__(self, p1: discord.abc.User, p2: discord.abc.User | None):
        super().__init__(p1, p2, "coinflip", timeout=180)
        self.p1_call: Literal["heads", "tails"] | None = None
        self.p2_call: Literal["heads", "tails"] | None = None
        self.outcome: Literal["heads", "tails"] | None = None

    def build_embed(self) -> discord.Embed:
        if self.outcome is not None:
            landed = "Heads" if self.outcome == "heads" else "Tails"
            lines = [f"🪙 **Outcome:** **{landed}**"]
            if self.p1_call:
                res1 = "✅ Correct" if self.p1_call == self.outcome else "❌ Missed"
                lines.append(f"**{self.p1.display_name}:** `{self.p1_call.title()}` — {res1}")
            if self.p2 and self.p2_call:
                res2 = "✅ Correct" if self.p2_call == self.outcome else "❌ Missed"
                lines.append(f"**{self.p2.display_name}:** `{self.p2_call.title()}` — {res2}")
            return make_embed("🪙 Coinflip Result", "\n".join(lines), XM_SUCCESS)

        if self.p2 is None:
            return make_embed(
                "🪙 Coinflip (Solo)",
                f"**Player:** {self.p1.mention}\nChoose **Heads** or **Tails** to flip the coin.",
                XM_PRIMARY,
            )

        if self.p1_call is None:
            return make_embed(
                "🪙 Coinflip — Player 1's Call",
                f"**Player 1:** {self.p1.mention} *(Your turn to call)*\n"
                f"**Player 2:** {self.p2.mention} *(Calls next and flips)*",
                XM_PRIMARY,
            )

        return make_embed(
            "🪙 Coinflip — Player 2's Call & Flip",
            f"**Player 1:** {self.p1.mention} called **`{self.p1_call.title()}`**\n"
            f"**Player 2:** {self.p2.mention} — choose **Heads** or **Tails** to flip!",
            XM_WARNING,
        )

    async def _call_side(self, interaction: discord.Interaction, side: Literal["heads", "tails"]):
        uid = interaction.user.id
        if self.outcome is not None:
            await _safe_send_ephemeral(interaction, "This coinflip is already complete.")
            return

        if self.p2 is None:
            if uid != self.p1.id:
                await _safe_send_ephemeral(interaction, "Only the player who started this flip can call it.")
                return
            self.p1_call = side
            self.outcome = random.choice(["heads", "tails"])
        elif self.p1_call is None:
            if uid != self.p1.id:
                await _safe_send_ephemeral(interaction, f"Waiting for {self.p1.mention} to call first.")
                return
            self.p1_call = side
            await interaction.response.edit_message(embed=self.build_embed(), view=self)
            return
        else:
            if uid != self.p2.id:
                await _safe_send_ephemeral(interaction, f"Waiting for {self.p2.mention} to call and flip.")
                return
            self.p2_call = side
            self.outcome = random.choice(["heads", "tails"])

        self._attach_postgame_buttons(row=1)
        await interaction.response.edit_message(embed=self.build_embed(), view=self)

    @discord.ui.button(label="Heads", style=discord.ButtonStyle.primary, row=0)
    async def heads_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._call_side(interaction, "heads")

    @discord.ui.button(label="Tails", style=discord.ButtonStyle.secondary, row=0)
    async def tails_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._call_side(interaction, "tails")


# ---------------------------------------------------------------------------
# 3. Blackjack (Concrete 6-Deck Shoe, Hit / Stand / Double Down)
# ---------------------------------------------------------------------------

SUITS = ["♠", "♥", "♦", "♣"]
RANKS = ["2", "3", "4", "5", "6", "7", "8", "9", "10", "J", "Q", "K", "A"]


def _new_shoe(decks: int = 6) -> list[str]:
    shoe = [f"{r}{s}" for _ in range(decks) for s in SUITS for r in RANKS]
    random.shuffle(shoe)
    return shoe


def _score_hand(hand: list[str]) -> tuple[int, bool]:
    total = 0
    aces = 0
    for card in hand:
        rank = card[:-1]
        if rank in {"J", "Q", "K"}:
            total += 10
        elif rank == "A":
            total += 11
            aces += 1
        else:
            total += int(rank)
    while total > 21 and aces > 0:
        total -= 10
        aces -= 1
    is_soft = aces > 0 and total <= 21
    return total, is_soft


class BlackjackView(BaseMinigameView):
    def __init__(self, p1: discord.abc.User, p2: discord.abc.User | None):
        super().__init__(p1, p2, "blackjack", timeout=300)
        self.shoe = _new_shoe(6)
        self.p1_hand = [self._draw(), self._draw()]
        self.p1_done = False
        self.p1_doubled = False

        self.p2_hand = [self._draw(), self._draw()] if p2 else []
        self.p2_done = False if p2 else True
        self.p2_doubled = False

        self.dealer_hand = [self._draw(), self._draw()] if not p2 else []
        self.turn_user_id: int | None = p1.id
        self.finished = False
        self.summary = ""

        if _score_hand(self.p1_hand)[0] == 21:
            self._finish_player_turn("p1")
        self._sync_button_states()

    def _draw(self) -> str:
        if not self.shoe:
            self.shoe = _new_shoe(6)
        return self.shoe.pop()

    def _fmt(self, hand: list[str], hide_hole: bool = False, doubled: bool = False) -> str:
        if hide_hole and len(hand) >= 2:
            return f"`{hand[0]}` `[??]`"
        total, soft = _score_hand(hand)
        suffix = f" ({total}{' soft' if soft else ''})"
        if total > 21:
            suffix += " **BUST**"
        elif len(hand) == 2 and total == 21:
            suffix += " **BLACKJACK**"
        if doubled:
            suffix += " [2x]"
        return " ".join(f"`{c}`" for c in hand) + suffix

    def _resolve_match(self):
        if self.p2 is None:
            while _score_hand(self.dealer_hand)[0] < 17:
                self.dealer_hand.append(self._draw())
            t1, _ = _score_hand(self.p1_hand)
            td, _ = _score_hand(self.dealer_hand)
            if t1 > 21:
                self.summary = f"💥 {self.p1.mention} busted with `{t1}`. Dealer wins with `{td}`."
            elif td > 21 or t1 > td:
                self.summary = f"🏆 **{self.p1.mention} wins!** (`{t1}` vs Dealer `{td}`)"
            elif td > t1:
                self.summary = f"Dealer wins (`{td}` vs `{t1}`)."
            else:
                self.summary = f"🤝 **Push (Tie)** at `{t1}`."
        else:
            t1, _ = _score_hand(self.p1_hand)
            t2, _ = _score_hand(self.p2_hand)
            assert self.p2 is not None
            if t1 > 21 and t2 > 21:
                self.summary = f"💥 Both players busted (`{t1}` & `{t2}`). No winner."
            elif t1 > 21:
                self.summary = f"🏆 **{self.p2.mention} wins!** {self.p1.mention} busted (`{t1}` vs `{t2}`)."
            elif t2 > 21:
                self.summary = f"🏆 **{self.p1.mention} wins!** {self.p2.mention} busted (`{t2}` vs `{t1}`)."
            elif t1 > t2:
                self.summary = f"🏆 **{self.p1.mention} wins!** (`{t1}` vs `{t2}`)"
            elif t2 > t1:
                self.summary = f"🏆 **{self.p2.mention} wins!** (`{t2}` vs `{t1}`)"
            else:
                self.summary = f"🤝 **Tie game!** Both finished with `{t1}`."

        self.turn_user_id = None
        self.finished = True
        self._attach_postgame_buttons(row=1)

    def _finish_player_turn(self, which: Literal["p1", "p2"]):
        if which == "p1":
            self.p1_done = True
            if self.p2 is not None:
                if _score_hand(self.p2_hand)[0] == 21:
                    self.p2_done = True
                    self._resolve_match()
                else:
                    self.turn_user_id = self.p2.id
            else:
                self._resolve_match()
        else:
            self.p2_done = True
            self._resolve_match()

    def _can_double_current(self) -> bool:
        if self.finished or self.turn_user_id is None:
            return False
        if self.turn_user_id == self.p1.id and len(self.p1_hand) == 2 and not self.p1_doubled:
            return _score_hand(self.p1_hand)[0] in {9, 10, 11}
        if self.p2 and self.turn_user_id == self.p2.id and len(self.p2_hand) == 2 and not self.p2_doubled:
            return _score_hand(self.p2_hand)[0] in {9, 10, 11}
        return False

    def _sync_button_states(self):
        can_dbl = self._can_double_current()
        for child in self.children:
            if isinstance(child, discord.ui.Button) and child.custom_id not in {"mg_rematch", "mg_back_lobby"}:
                if self.finished:
                    child.disabled = True
                elif child.custom_id == "bj_double":
                    child.disabled = not can_dbl
                else:
                    child.disabled = False

    def build_embed(self) -> discord.Embed:
        if self.p2 is None:
            body = (
                f"**{self.p1.display_name}:** {self._fmt(self.p1_hand, doubled=self.p1_doubled)}\n"
                f"**Dealer:** {self._fmt(self.dealer_hand, hide_hole=not self.finished)}"
            )
        else:
            p1_tag = " *(Turn)*" if not self.p1_done and self.turn_user_id == self.p1.id else " *(Done)*"
            p2_tag = (
                " *(Turn)*"
                if not self.p2_done and self.turn_user_id == self.p2.id
                else (" *(Waiting)*" if not self.p1_done else " *(Done)*")
            )
            body = (
                f"**{self.p1.display_name}{p1_tag}:** {self._fmt(self.p1_hand, doubled=self.p1_doubled)}\n"
                f"**{self.p2.display_name}{p2_tag}:** {self._fmt(self.p2_hand, doubled=self.p2_doubled)}"
            )

        rules_note = "*Rules: Closest to 21 without busting. Double Down available on 9–11 with 2 cards.*"
        if self.finished:
            return make_embed("🃏 Blackjack — Final", f"{body}\n\n{self.summary}", XM_SUCCESS)
        return make_embed(
            "🃏 Blackjack",
            f"{body}\n\n**Active Turn:** <@{self.turn_user_id}>\n{rules_note}",
            XM_PRIMARY,
        )

    @discord.ui.button(label="Hit", style=discord.ButtonStyle.success, custom_id="bj_hit", row=0)
    async def hit_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        if self.finished or self.turn_user_id is None:
            await _safe_send_ephemeral(interaction, "This Blackjack hand is over.")
            return
        if interaction.user.id != self.turn_user_id:
            await _safe_send_ephemeral(interaction, f"Wait for <@{self.turn_user_id}>'s turn.")
            return

        if self.turn_user_id == self.p1.id:
            self.p1_hand.append(self._draw())
            score, _ = _score_hand(self.p1_hand)
            if score >= 21:
                self._finish_player_turn("p1")
        else:
            assert self.p2 is not None
            self.p2_hand.append(self._draw())
            score, _ = _score_hand(self.p2_hand)
            if score >= 21:
                self._finish_player_turn("p2")

        self._sync_button_states()
        await interaction.response.edit_message(embed=self.build_embed(), view=self)

    @discord.ui.button(label="Stand", style=discord.ButtonStyle.secondary, custom_id="bj_stand", row=0)
    async def stand_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        if self.finished or self.turn_user_id is None:
            await _safe_send_ephemeral(interaction, "This Blackjack hand is over.")
            return
        if interaction.user.id != self.turn_user_id:
            await _safe_send_ephemeral(interaction, f"Wait for <@{self.turn_user_id}>'s turn.")
            return

        if self.turn_user_id == self.p1.id:
            self._finish_player_turn("p1")
        else:
            self._finish_player_turn("p2")

        self._sync_button_states()
        await interaction.response.edit_message(embed=self.build_embed(), view=self)

    @discord.ui.button(label="Double Down", style=discord.ButtonStyle.primary, custom_id="bj_double", row=0)
    async def double_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        if self.finished or self.turn_user_id is None:
            await _safe_send_ephemeral(interaction, "This Blackjack hand is over.")
            return
        if interaction.user.id != self.turn_user_id:
            await _safe_send_ephemeral(interaction, f"Wait for <@{self.turn_user_id}>'s turn.")
            return
        if not self._can_double_current():
            await _safe_send_ephemeral(
                interaction, "Double Down is only allowed on 9, 10, or 11 with your first two cards."
            )
            return

        if self.turn_user_id == self.p1.id:
            self.p1_doubled = True
            self.p1_hand.append(self._draw())
            self._finish_player_turn("p1")
        else:
            self.p2_doubled = True
            self.p2_hand.append(self._draw())
            self._finish_player_turn("p2")

        self._sync_button_states()
        await interaction.response.edit_message(embed=self.build_embed(), view=self)


# ---------------------------------------------------------------------------
# 4. Chess (Full Legal Engine via python-chess + Safe Fallback)
# ---------------------------------------------------------------------------

CHESS_UNICODE = {
    "K": "♔", "Q": "♕", "R": "♖", "B": "♗", "N": "♘", "P": "♙",
    "k": "♚", "q": "♛", "r": "♜", "b": "♝", "n": "♞", "p": "♟",
}


class FallbackChessEngine:
    INITIAL = [
        ["r", "n", "b", "q", "k", "b", "n", "r"],
        ["p", "p", "p", "p", "p", "p", "p", "p"],
        [None] * 8,
        [None] * 8,
        [None] * 8,
        [None] * 8,
        ["P", "P", "P", "P", "P", "P", "P", "P"],
        ["R", "N", "B", "Q", "K", "B", "N", "R"],
    ]

    def __init__(self):
        self.grid = [r[:] for r in self.INITIAL]
        self.white_turn = True
        self.over = False
        self.outcome_msg = ""

    @staticmethod
    def _sq(token: str) -> tuple[int, int] | None:
        token = token.strip().lower()
        if len(token) != 2 or token[0] not in "abcdefgh" or token[1] not in "12345678":
            return None
        return 8 - int(token[1]), "abcdefgh".index(token[0])

    def apply_move(self, text: str) -> tuple[bool, str]:
        cleaned = text.strip().lower().replace("-", "").replace("+", "").replace("#", "")
        if len(cleaned) < 4:
            return False, "Enter a move like `e2e4` or `g1f3`."
        s1 = self._sq(cleaned[:2])
        s2 = self._sq(cleaned[2:4])
        if not s1 or not s2:
            return False, "Invalid squares. Example: `e2e4`."
        r1, c1 = s1
        r2, c2 = s2
        if (r1, c1) == (r2, c2):
            return False, "Origin and destination squares must be different."
        piece = self.grid[r1][c1]
        if not piece:
            return False, f"No piece on `{cleaned[:2]}`."
        if piece.isupper() != self.white_turn:
            return False, "That piece is not yours to move."
        target = self.grid[r2][c2]
        if target and target.isupper() == piece.isupper():
            return False, "Cannot capture your own piece."

        dr = r2 - r1
        dc = c2 - c1
        kind = piece.lower()
        if kind == "n" and sorted([abs(dr), abs(dc)]) != [1, 2]:
            return False, "Knights move in an L-shape."
        elif kind == "b" and abs(dr) != abs(dc):
            return False, "Bishops move diagonally."
        elif kind == "r" and dr != 0 and dc != 0:
            return False, "Rooks move horizontally or vertically."
        elif kind == "q" and dr != 0 and dc != 0 and abs(dr) != abs(dc):
            return False, "Queens move orthogonally or diagonally."
        elif kind == "k" and max(abs(dr), abs(dc)) > 1:
            return False, "Kings move one square."
        elif kind == "p":
            step = -1 if piece.isupper() else 1
            start = 6 if piece.isupper() else 1
            if dc == 0 and target is None:
                if dr == step or (r1 == start and dr == 2 * step and self.grid[r1 + step][c1] is None):
                    pass
                else:
                    return False, "Illegal pawn forward move."
            elif abs(dc) == 1 and dr == step and target is not None:
                pass
            else:
                return False, "Illegal pawn move."

        if kind in {"b", "r", "q"}:
            sr = (dr > 0) - (dr < 0)
            sc = (dc > 0) - (dc < 0)
            cr, cc = r1 + sr, c1 + sc
            while (cr, cc) != (r2, c2):
                if self.grid[cr][cc] is not None:
                    return False, "Path is blocked by another piece."
                cr += sr
                cc += sc

        captured_king = target is not None and target.lower() == "k"
        self.grid[r2][c2] = piece
        self.grid[r1][c1] = None

        if kind == "p" and r2 in {0, 7}:
            promo = cleaned[4:5].lower() if len(cleaned) >= 5 else "q"
            if promo not in {"q", "r", "b", "n"}:
                promo = "q"
            self.grid[r2][c2] = promo.upper() if piece.isupper() else promo

        if captured_king:
            self.over = True
            self.outcome_msg = f"{'White' if piece.isupper() else 'Black'} wins!"
            return True, cleaned[:4]

        self.white_turn = not self.white_turn
        return True, cleaned[:4]

    def render(self) -> str:
        out = []
        for r in range(8):
            row_icons = [
                CHESS_UNICODE[self.grid[r][c]]
                if self.grid[r][c]
                else ("⬜" if (r + c) % 2 == 0 else "⬛")
                for c in range(8)
            ]
            out.append(f"`{8 - r}` " + "".join(row_icons))
        out.append("    `a b c d e f g h`")
        return "\n".join(out)


class ChessMoveModal(discord.ui.Modal, title="Submit Chess Move"):
    move_field = discord.ui.TextInput(
        label="Move (SAN like Nf3 or UCI like e2e4)",
        placeholder="e2e4",
        min_length=2,
        max_length=10,
        required=True,
    )

    def __init__(self, view: "ChessMatchView"):
        super().__init__()
        self.chess_view = view

    async def on_submit(self, interaction: discord.Interaction):
        await self.chess_view.process_move(interaction, self.move_field.value)


class ChessMatchView(BaseMinigameView):
    def __init__(self, white_player: discord.abc.User, black_player: discord.abc.User):
        super().__init__(white_player, black_player, "chess", timeout=900)
        self.white = white_player
        self.black = black_player
        self.engine = pychess.Board() if HAS_PYCHESS else FallbackChessEngine()
        self.status_note = "White to move first."
        self.finished = False

    @property
    def current_player(self) -> discord.abc.User:
        is_white = self.engine.turn if HAS_PYCHESS else self.engine.white_turn
        return self.white if is_white else self.black

    def _render_board(self) -> str:
        if HAS_PYCHESS:
            rows = []
            for rank in range(7, -1, -1):
                cells = []
                for file in range(8):
                    sq = pychess.square(file, rank)
                    piece = self.engine.piece_at(sq)
                    if piece:
                        cells.append(CHESS_UNICODE[piece.symbol()])
                    else:
                        cells.append("⬜" if (rank + file) % 2 == 1 else "⬛")
                rows.append(f"`{rank + 1}` " + "".join(cells))
            rows.append("    `a b c d e f g h`")
            return "\n".join(rows)
        return self.engine.render()

    def build_embed(self) -> discord.Embed:
        engine_label = "FIDE legal moves (`python-chess`)" if HAS_PYCHESS else "Standard movement fallback"
        if self.finished:
            return make_embed(
                "♟️ Chess — Match Over",
                f"**White:** {self.white.mention} vs **Black:** {self.black.mention}\n"
                f"🏁 **{self.status_note}**\n\n{self._render_board()}",
                XM_SUCCESS,
                fields=[("Rules Engine", engine_label, True)],
            )
        side = "White (♔)" if self.current_player.id == self.white.id else "Black (♚)"
        return make_embed(
            "♟️ Chess",
            f"**White:** {self.white.mention} vs **Black:** {self.black.mention}\n"
            f"**Turn:** {self.current_player.mention} — **{side}**\n"
            f"*Last action:* {self.status_note}\n\n{self._render_board()}",
            XM_PRIMARY,
            fields=[("Rules Engine", engine_label, True)],
        )

    async def process_move(self, interaction: discord.Interaction, raw_move: str):
        if self.finished:
            await _safe_send_ephemeral(interaction, "This chess match is already over.")
            return
        if interaction.user.id != self.current_player.id:
            await _safe_send_ephemeral(interaction, f"It is currently {self.current_player.mention}'s turn.")
            return

        cleaned = raw_move.strip()
        if HAS_PYCHESS:
            chosen = None
            try:
                chosen = self.engine.parse_san(cleaned)
            except Exception:
                try:
                    uci_str = cleaned.lower()
                    cand = pychess.Move.from_uci(uci_str)
                    if cand in self.engine.legal_moves:
                        chosen = cand
                    elif len(uci_str) == 4:
                        for promo in (pychess.QUEEN, pychess.ROOK, pychess.BISHOP, pychess.KNIGHT):
                            promo_cand = pychess.Move(cand.from_square, cand.to_square, promotion=promo)
                            if promo_cand in self.engine.legal_moves:
                                chosen = promo_cand
                                break
                except Exception:
                    chosen = None

            if chosen is None:
                await _safe_send_ephemeral(
                    interaction,
                    f"Illegal move `{cleaned}`. Enter a legal SAN move (e.g. `Nf3`) or UCI move (e.g. `e2e4`).",
                )
                return

            san_str = self.engine.san(chosen)
            self.engine.push(chosen)
            self.status_note = f"`{san_str}` by {interaction.user.display_name}"

            if self.engine.is_game_over(claim_draw=True):
                self.finished = True
                outcome = self.engine.outcome(claim_draw=True)
                if outcome and outcome.winner is True:
                    self.status_note = f"Checkmate! {self.white.mention} (White) wins!"
                elif outcome and outcome.winner is False:
                    self.status_note = f"Checkmate! {self.black.mention} (Black) wins!"
                else:
                    reason = outcome.termination.name.replace("_", " ").lower() if outcome else "draw"
                    self.status_note = f"Draw by {reason}."
        else:
            ok, info = self.engine.apply_move(cleaned)
            if not ok:
                await _safe_send_ephemeral(interaction, info)
                return
            self.status_note = f"`{info}` by {interaction.user.display_name}"
            if self.engine.over:
                self.finished = True
                self.status_note = self.engine.outcome_msg

        if self.finished:
            self._attach_postgame_buttons(row=1)
        await interaction.response.edit_message(embed=self.build_embed(), view=self)

    @discord.ui.button(label="Make Move", style=discord.ButtonStyle.primary, row=0)
    async def make_move_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        if self.finished:
            await _safe_send_ephemeral(interaction, "This chess match is already over.")
            return
        if interaction.user.id != self.current_player.id:
            await _safe_send_ephemeral(interaction, f"Wait for {self.current_player.mention} to move.")
            return
        await interaction.response.send_modal(ChessMoveModal(self))

    @discord.ui.button(label="Resign", style=discord.ButtonStyle.danger, row=0)
    async def resign_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        if self.finished:
            await _safe_send_ephemeral(interaction, "This chess match is already over.")
            return
        if interaction.user.id not in {self.white.id, self.black.id}:
            await _safe_send_ephemeral(interaction, "Only players in this game can resign.")
            return
        winner = self.black if interaction.user.id == self.white.id else self.white
        self.finished = True
        self.status_note = f"{interaction.user.mention} resigned. {winner.mention} wins!"
        self._attach_postgame_buttons(row=1)
        await interaction.response.edit_message(embed=self.build_embed(), view=self)


# ---------------------------------------------------------------------------
# 5. Tic-Tac-Toe (Concrete 3x3 Turn Flow)
# ---------------------------------------------------------------------------

class TTTCellButton(discord.ui.Button["TicTacToeView"]):
    def __init__(self, row: int, col: int):
        super().__init__(label="\u200b", style=discord.ButtonStyle.secondary, row=row)
        self.r = row
        self.c = col

    async def callback(self, interaction: discord.Interaction):
        view = self.view
        assert view is not None
        if view.finished:
            await _safe_send_ephemeral(interaction, "This game is already finished.")
            return
        if interaction.user.id != view.current_player.id:
            await _safe_send_ephemeral(interaction, f"It is {view.current_player.mention}'s turn.")
            return
        if view.board[self.r][self.c] is not None:
            await _safe_send_ephemeral(interaction, "Square already occupied.")
            return

        mark = "X" if view.p1_turn else "O"
        view.board[self.r][self.c] = mark
        self.label = mark
        self.disabled = True
        self.style = discord.ButtonStyle.danger if mark == "X" else discord.ButtonStyle.primary

        winner_mark = view.winner()
        if winner_mark:
            view.finished = True
            winner = view.p1 if winner_mark == "X" else view.p2
            view._attach_postgame_buttons(row=3)
            await interaction.response.edit_message(
                embed=make_embed(
                    "⭕ Tic-Tac-Toe — Winner!",
                    f"🏆 **{winner.mention} (`{winner_mark}`)** wins!",
                    XM_SUCCESS,
                ),
                view=view,
            )
            return

        if all(cell is not None for row in view.board for cell in row):
            view.finished = True
            view._attach_postgame_buttons(row=3)
            await interaction.response.edit_message(
                embed=make_embed("⭕ Tic-Tac-Toe — Draw", "🤝 All 9 squares filled with no winner.", XM_WARNING),
                view=view,
            )
            return

        view.p1_turn = not view.p1_turn
        await interaction.response.edit_message(embed=view.build_embed(), view=view)


class TicTacToeView(BaseMinigameView):
    def __init__(self, p1: discord.abc.User, p2: discord.abc.User):
        super().__init__(p1, p2, "tictactoe", timeout=300)
        self.p2: discord.abc.User = p2
        self.board: list[list[str | None]] = [[None for _ in range(3)] for _ in range(3)]
        self.p1_turn = True
        self.finished = False

        for r in range(3):
            for c in range(3):
                self.add_item(TTTCellButton(r, c))

    @property
    def current_player(self) -> discord.abc.User:
        return self.p1 if self.p1_turn else self.p2

    def winner(self) -> str | None:
        lines = []
        for i in range(3):
            lines.append(self.board[i])
            lines.append([self.board[0][i], self.board[1][i], self.board[2][i]])
        lines.append([self.board[0][0], self.board[1][1], self.board[2][2]])
        lines.append([self.board[0][2], self.board[1][1], self.board[2][0]])
        for line in lines:
            if line[0] and line[0] == line[1] == line[2]:
                return line[0]
        return None

    def build_embed(self) -> discord.Embed:
        mark = "X" if self.p1_turn else "O"
        return make_embed(
            "⭕ Tic-Tac-Toe",
            f"**Player 1 (`X`):** {self.p1.mention}\n"
            f"**Player 2 (`O`):** {self.p2.mention}\n\n"
            f"**Turn:** {self.current_player.mention} (`{mark}`)",
            XM_PRIMARY,
        )


# ---------------------------------------------------------------------------
# 6. Connect 4 (6x7), Connect 6 (9x10 Large), & Connect 8 (11x14 MEGA)
# ---------------------------------------------------------------------------

CONNECT_CONFIGS: dict[str, tuple[int, int, int, str]] = {
    "connect4": (6, 7, 4, "Connect 4"),
    "connect6": (9, 10, 6, "Connect 6 (Large Board)"),
    "connect8": (11, 14, 8, "Connect 8 (MEGA Board)"),
}

COL_HEADER_ICONS = [
    "1️⃣", "2️⃣", "3️⃣", "4️⃣", "5️⃣", "6️⃣", "7️⃣",
    "8️⃣", "9️⃣", "🔟", "🇦", "🇧", "🇨", "🇩",
]


class ConnectNColumnButton(discord.ui.Button["ConnectNView"]):
    def __init__(self, col: int):
        # Max 5 buttons per row so up to 14 columns fit cleanly across rows 0, 1, and 2
        super().__init__(
            label=str(col + 1),
            style=discord.ButtonStyle.secondary,
            row=col // 5,
        )
        self.col = col

    async def callback(self, interaction: discord.Interaction):
        view = self.view
        assert view is not None
        if view.finished:
            await _safe_send_ephemeral(interaction, f"This {view.title_label} match is already finished.")
            return
        if interaction.user.id != view.current_player.id:
            await _safe_send_ephemeral(interaction, f"It is {view.current_player.mention}'s turn.")
            return

        landed_row = None
        for r in range(view.rows - 1, -1, -1):
            if view.grid[r][self.col] is None:
                view.grid[r][self.col] = view.current_disc
                landed_row = r
                break

        if landed_row is None:
            await _safe_send_ephemeral(interaction, f"Column {self.col + 1} is full. Choose another column.")
            return

        view.last_drop = (landed_row, self.col)

        # Disable this column button immediately if top slot is now full
        if view.grid[0][self.col] is not None:
            self.disabled = True

        if view.check_connect(landed_row, self.col, view.current_disc):
            view.finished = True
            view._attach_postgame_buttons(row=(view.cols - 1) // 5 + 1)
            await interaction.response.edit_message(
                embed=make_embed(
                    f"🔴 {view.title_label} — Winner!",
                    f"🏆 {view.current_player.mention} ({view.current_disc}) connected **{view.target}** in a row!\n\n"
                    f"{view.render_grid()}",
                    XM_SUCCESS,
                ),
                view=view,
            )
            return

        if all(view.grid[0][c] is not None for c in range(view.cols)):
            view.finished = True
            view._attach_postgame_buttons(row=(view.cols - 1) // 5 + 1)
            await interaction.response.edit_message(
                embed=make_embed(
                    f"🔴 {view.title_label} — Draw",
                    f"🤝 Board is completely full!\n\n{view.render_grid()}",
                    XM_WARNING,
                ),
                view=view,
            )
            return

        view.p1_turn = not view.p1_turn
        await interaction.response.edit_message(embed=view.build_embed(), view=view)


class ConnectNView(BaseMinigameView):
    def __init__(self, p1: discord.abc.User, p2: discord.abc.User, game_key: str = "connect4"):
        rows, cols, target, title_label = CONNECT_CONFIGS[game_key]
        # Longer timeout for Connect 6 and MEGA Connect 8
        timeout = 420 if target == 4 else (900 if target == 6 else 1800)
        super().__init__(p1, p2, game_key, timeout=timeout)
        self.p2: discord.abc.User = p2
        self.rows = rows
        self.cols = cols
        self.target = target
        self.title_label = title_label
        self.grid: list[list[str | None]] = [[None for _ in range(cols)] for _ in range(rows)]
        self.p1_turn = True
        self.finished = False
        self.last_drop: tuple[int, int] | None = None

        for c in range(cols):
            self.add_item(ConnectNColumnButton(c))

    @property
    def current_player(self) -> discord.abc.User:
        return self.p1 if self.p1_turn else self.p2

    @property
    def current_disc(self) -> str:
        return "🔴" if self.p1_turn else "🟡"

    def check_connect(self, r: int, c: int, disc: str) -> bool:
        for dr, dc in ((0, 1), (1, 0), (1, 1), (1, -1)):
            count = 1
            for sign in (1, -1):
                nr, nc = r + sign * dr, c + sign * dc
                while 0 <= nr < self.rows and 0 <= nc < self.cols and self.grid[nr][nc] == disc:
                    count += 1
                    nr += sign * dr
                    nc += sign * dc
            if count >= self.target:
                return True
        return False

    def render_grid(self) -> str:
        lines = []
        for r_idx, row in enumerate(self.grid):
            row_chars = []
            for c_idx, cell in enumerate(row):
                if cell is None:
                    row_chars.append("⚫")
                elif self.last_drop == (r_idx, c_idx):
                    row_chars.append("💢" if cell == "🔴" else "⭐")
                else:
                    row_chars.append(cell)
            lines.append("".join(row_chars))

        if self.cols <= 10:
            lines.append("".join(COL_HEADER_ICONS[: self.cols]))
        else:
            lines.append("".join(COL_HEADER_ICONS[:10]) + "`11 12 13 14`")
        return "\n".join(lines)

    def build_embed(self) -> discord.Embed:
        last_note = (
            f" • Last drop: **Col {self.last_drop[1] + 1}**"
            if self.last_drop is not None
            else ""
        )
        return make_embed(
            f"🔴 {self.title_label}",
            f"**Player 1 (🔴):** {self.p1.mention}\n"
            f"**Player 2 (🟡):** {self.p2.mention}\n"
            f"**Goal:** Connect **{self.target}** in a row ({self.rows}×{self.cols} grid)\n"
            f"**Turn:** {self.current_player.mention} ({self.current_disc}){last_note}\n\n"
            f"{self.render_grid()}",
            XM_PRIMARY,
        )


# ---------------------------------------------------------------------------
# 7. Battleship (6x6 Fleet Setup + Secret Ship Positioning + Artillery Fire)
# ---------------------------------------------------------------------------

BS_SIZE = 6
BS_SHIPS = [("Destroyer", 3), ("Patrol Boat", 2), ("Submarine", 2)]  # 7 total ship cells


def _generate_random_fleet() -> set[tuple[int, int]]:
    occupied: set[tuple[int, int]] = set()
    for _, length in BS_SHIPS:
        placed = False
        while not placed:
            horiz = random.choice([True, False])
            r = random.randint(0, BS_SIZE - (1 if horiz else length))
            c = random.randint(0, BS_SIZE - (length if horiz else 1))
            cells = {(r, c + i) if horiz else (r + i, c) for i in range(length)}
            if not (cells & occupied):
                occupied |= cells
                placed = True
    return occupied


def _parse_fleet_coords(raw: str) -> tuple[set[tuple[int, int]] | None, str | None]:
    tokens = [t.strip().upper() for t in raw.replace(",", " ").split() if t.strip()]
    if len(tokens) != 7:
        return None, "Provide exactly **7** coordinates (e.g. `A1 A2 A3 C4 D4 F1 F2`)."
    coords: set[tuple[int, int]] = set()
    for tok in tokens:
        if len(tok) != 2 or tok[0] not in "ABCDEF" or tok[1] not in "123456":
            return None, f"Invalid coordinate `{tok}`. Use rows `A-F` and columns `1-6` (e.g. `B3`)."
        coords.add(("ABCDEF".index(tok[0]), int(tok[1]) - 1))
    if len(coords) != 7:
        return None, "All 7 coordinates must be unique squares."
    return coords, None


class BattleshipCustomModal(discord.ui.Modal, title="Place 7 Fleet Coordinates (A1–F6)"):
    coords_input = discord.ui.TextInput(
        label="7 Coordinates (space or comma separated)",
        placeholder="A1 A2 A3 C4 D4 F1 F2",
        min_length=14,
        max_length=40,
        required=True,
    )

    def __init__(self, game: "BattleshipView", is_p1: bool):
        super().__init__()
        self.game = game
        self.is_p1 = is_p1

    async def on_submit(self, interaction: discord.Interaction):
        fleet, err = _parse_fleet_coords(self.coords_input.value)
        if err or fleet is None:
            await _safe_send_ephemeral(interaction, err or "Invalid coordinates.")
            return
        await self.game.set_player_fleet(interaction, self.is_p1, fleet)


class BattleshipSetupControls(discord.ui.View):
    def __init__(self, game: "BattleshipView", is_p1: bool):
        super().__init__(timeout=180)
        self.game = game
        self.is_p1 = is_p1

    @discord.ui.button(label="Auto-Place Fleet", emoji="🎲", style=discord.ButtonStyle.success)
    async def auto_place(self, interaction: discord.Interaction, button: discord.ui.Button):
        fleet = _generate_random_fleet()
        await self.game.set_player_fleet(interaction, self.is_p1, fleet)
        self.stop()

    @discord.ui.button(label="Custom Coordinates", emoji="✏️", style=discord.ButtonStyle.primary)
    async def custom_place(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(BattleshipCustomModal(self.game, self.is_p1))


class BattleshipFireModal(discord.ui.Modal, title="Fire Artillery Strike (A1–F6)"):
    target_input = discord.ui.TextInput(
        label="Target Square (Row A–F + Col 1–6)",
        placeholder="C4",
        min_length=2,
        max_length=3,
        required=True,
    )

    def __init__(self, game: "BattleshipView"):
        super().__init__()
        self.game = game

    async def on_submit(self, interaction: discord.Interaction):
        await self.game.process_shot(interaction, self.target_input.value)


class BattleshipView(BaseMinigameView):
    def __init__(self, p1: discord.abc.User, p2: discord.abc.User):
        super().__init__(p1, p2, "battleship", timeout=900)
        self.p2: discord.abc.User = p2
        self.p1_ships: set[tuple[int, int]] | None = None
        self.p2_ships: set[tuple[int, int]] | None = None
        self.p1_shots: set[tuple[int, int]] = set()
        self.p2_shots: set[tuple[int, int]] = set()
        self.p1_turn = True
        self.finished = False
        self.last_event = "Both players must deploy their 7-tile fleets first!"

    @property
    def setup_complete(self) -> bool:
        return self.p1_ships is not None and self.p2_ships is not None

    @property
    def current_player(self) -> discord.abc.User:
        return self.p1 if self.p1_turn else self.p2

    def _render_radar(self, target_ships: set[tuple[int, int]] | None, shots_taken: set[tuple[int, int]], reveal: bool = False) -> str:
        ships = target_ships or set()
        lines = ["⬛1️⃣2️⃣3️⃣4️⃣5️⃣6️⃣"]
        row_labels = ["🇦", "🇧", "🇨", "🇩", "🇪", "🇫"]
        for r in range(BS_SIZE):
            cells = []
            for c in range(BS_SIZE):
                pos = (r, c)
                if pos in shots_taken and pos in ships:
                    cells.append("💥")
                elif pos in shots_taken:
                    cells.append("⬜")
                elif reveal and pos in ships:
                    cells.append("🚢")
                else:
                    cells.append("🌊")
            lines.append(row_labels[r] + "".join(cells))
        return "\n".join(lines)

    def _format_fleet_preview(self, fleet: set[tuple[int, int]]) -> str:
        coords = sorted(f"{'ABCDEF'[r]}{c + 1}" for r, c in fleet)
        return ", ".join(f"`{x}`" for x in coords)

    async def set_player_fleet(self, interaction: discord.Interaction, is_p1: bool, fleet: set[tuple[int, int]]):
        expected_id = self.p1.id if is_p1 else self.p2.id
        if interaction.user.id != expected_id:
            await _safe_send_ephemeral(interaction, "This setup prompt belongs to the other player.")
            return

        if is_p1:
            self.p1_ships = fleet
        else:
            self.p2_ships = fleet

        await _safe_send_ephemeral(
            interaction,
            f"✅ Fleet deployed at: {self._format_fleet_preview(fleet)}",
        )

        if self.setup_complete:
            self.last_event = f"All fleets ready! {self.p1.mention} fires first."
            self.clear_items()
            fire_btn = discord.ui.Button(label="Fire Shot", emoji="🎯", style=discord.ButtonStyle.danger, row=0)
            fire_btn.callback = self._on_fire_click
            self.add_item(fire_btn)

            radar_btn = discord.ui.Button(label="View My Fleet", emoji="🚢", style=discord.ButtonStyle.secondary, row=0)
            radar_btn.callback = self._on_view_own_fleet
            self.add_item(radar_btn)

        if self.message is not None:
            try:
                await self.message.edit(embed=self.build_embed(), view=self)
            except discord.HTTPException:
                pass

    def build_embed(self) -> discord.Embed:
        if not self.setup_complete:
            p1_status = "✅ Ready" if self.p1_ships is not None else "⏳ Deploying..."
            p2_status = "✅ Ready" if self.p2_ships is not None else "⏳ Deploying..."
            return make_embed(
                "🚢 Battleship — Fleet Deployment",
                f"**Player 1:** {self.p1.mention} ({p1_status})\n"
                f"**Player 2:** {self.p2.mention} ({p2_status})\n\n"
                f"Click **Deploy Fleet** below to secretly position your 7 ship tiles (`A1–F6`).",
                XM_PRIMARY,
            )

        assert self.p1_ships is not None and self.p2_ships is not None
        p1_hits = len(self.p1_shots & self.p2_ships)
        p2_hits = len(self.p2_shots & self.p1_ships)

        desc = (
            f"**{self.p1.display_name}:** `{p1_hits}/7` enemy tiles sunk\n"
            f"**{self.p2.display_name}:** `{p2_hits}/7` enemy tiles sunk\n"
            f"*{self.last_event}*\n\n"
            f"**{self.p1.display_name}'s Radar (Shots at {self.p2.display_name}):**\n"
            f"{self._render_radar(self.p2_ships, self.p1_shots, reveal=self.finished)}\n\n"
            f"**{self.p2.display_name}'s Radar (Shots at {self.p1.display_name}):**\n"
            f"{self._render_radar(self.p1_ships, self.p2_shots, reveal=self.finished)}"
        )
        if self.finished:
            return make_embed("🚢 Battleship — Victory!", desc, XM_SUCCESS)
        return make_embed(
            f"🚢 Battleship — {self.current_player.display_name}'s Turn",
            f"**Active Turn:** {self.current_player.mention}\n{desc}",
            XM_PRIMARY,
        )

    @discord.ui.button(label="Deploy Fleet", emoji="⚓", style=discord.ButtonStyle.primary, row=0)
    async def deploy_fleet_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        uid = interaction.user.id
        if uid not in {self.p1.id, self.p2.id}:
            await _safe_send_ephemeral(interaction, "Only players in this match can deploy fleets.")
            return
        is_p1 = uid == self.p1.id
        await interaction.response.send_message(
            "Choose how to place your 7 ship tiles on the `6×6` grid (`A1–F6`):",
            view=BattleshipSetupControls(self, is_p1=is_p1),
            ephemeral=True,
        )

    async def _on_view_own_fleet(self, interaction: discord.Interaction):
        uid = interaction.user.id
        if uid == self.p1.id and self.p1_ships is not None:
            grid = self._render_radar(self.p1_ships, self.p2_shots, reveal=True)
            await _safe_send_ephemeral(interaction, f"**Your Fleet & Incoming Fire:**\n{grid}")
        elif uid == self.p2.id and self.p2_ships is not None:
            grid = self._render_radar(self.p2_ships, self.p1_shots, reveal=True)
            await _safe_send_ephemeral(interaction, f"**Your Fleet & Incoming Fire:**\n{grid}")
        else:
            await _safe_send_ephemeral(interaction, "You do not have a fleet in this game.")

    async def _on_fire_click(self, interaction: discord.Interaction):
        if self.finished:
            await _safe_send_ephemeral(interaction, "This Battleship match is over.")
            return
        if interaction.user.id != self.current_player.id:
            await _safe_send_ephemeral(interaction, f"Wait for {self.current_player.mention}'s turn to fire.")
            return
        await interaction.response.send_modal(BattleshipFireModal(self))

    async def process_shot(self, interaction: discord.Interaction, raw_coord: str):
        if self.finished:
            await _safe_send_ephemeral(interaction, "This Battleship match is over.")
            return
        if interaction.user.id != self.current_player.id:
            await _safe_send_ephemeral(interaction, f"It is {self.current_player.mention}'s turn.")
            return

        tok = raw_coord.strip().upper()
        if len(tok) != 2 or tok[0] not in "ABCDEF" or tok[1] not in "123456":
            await _safe_send_ephemeral(interaction, f"Invalid coordinate `{raw_coord}`. Enter `A1` through `F6`.")
            return

        pos = ("ABCDEF".index(tok[0]), int(tok[1]) - 1)
        assert self.p1_ships is not None and self.p2_ships is not None

        if self.p1_turn:
            if pos in self.p1_shots:
                await _safe_send_ephemeral(interaction, f"You already fired at `{tok}`.")
                return
            self.p1_shots.add(pos)
            is_hit = pos in self.p2_ships
            hits_total = len(self.p1_shots & self.p2_ships)
            self.last_event = f"🎯 {self.p1.mention} fired at **`{tok}`** — **{'DIRECT HIT! 💥' if is_hit else 'Splash (Miss) 🌊'}**"
            if hits_total >= 7:
                self.finished = True
                self.last_event = f"🏆 **{self.p1.mention} sank all enemy ships!**"
        else:
            if pos in self.p2_shots:
                await _safe_send_ephemeral(interaction, f"You already fired at `{tok}`.")
                return
            self.p2_shots.add(pos)
            is_hit = pos in self.p1_ships
            hits_total = len(self.p2_shots & self.p1_ships)
            self.last_event = f"🎯 {self.p2.mention} fired at **`{tok}`** — **{'DIRECT HIT! 💥' if is_hit else 'Splash (Miss) 🌊'}**"
            if hits_total >= 7:
                self.finished = True
                self.last_event = f"🏆 **{self.p2.mention} sank all enemy ships!**"

        if self.finished:
            self._attach_postgame_buttons(row=1)
        else:
            self.p1_turn = not self.p1_turn

        await interaction.response.edit_message(embed=self.build_embed(), view=self)


# ---------------------------------------------------------------------------
# 8. High-Low Dice Duel (2d6 with 1 Optional Reroll)
# ---------------------------------------------------------------------------

DICE_FACES = {1: "⚀", 2: "⚁", 3: "⚂", 4: "⚃", 5: "⚄", 6: "⚅"}


class HighLowDiceView(BaseMinigameView):
    def __init__(self, p1: discord.abc.User, p2: discord.abc.User | None):
        super().__init__(p1, p2, "dice", timeout=240)
        self.p1_dice = [random.randint(1, 6), random.randint(1, 6)]
        self.p1_rerolled = False
        self.p1_locked = False

        self.p2_dice = [random.randint(1, 6), random.randint(1, 6)] if p2 else []
        self.p2_rerolled = False
        self.p2_locked = False if p2 else True

        self.house_dice = [random.randint(1, 6), random.randint(1, 6)] if not p2 else []
        self.finished = False
        self.summary = ""

    def _fmt_dice(self, dice: list[int], hide: bool = False) -> str:
        if hide:
            return "`[?]` `[?]` *(Hidden until locked)*"
        faces = " ".join(f"{DICE_FACES[d]} `{d}`" for d in dice)
        return f"{faces} — **Total: `{sum(dice)}`**"

    def _resolve_if_ready(self):
        if self.p2 is None:
            if not self.p1_locked:
                return
            s1 = sum(self.p1_dice)
            sh = sum(self.house_dice)
            if s1 > sh:
                self.summary = f"🏆 **{self.p1.mention} wins!** (`{s1}` vs House `{sh}`)"
            elif sh > s1:
                self.summary = f"🎲 House wins (`{sh}` vs `{s1}`)."
            else:
                self.summary = f"🤝 **Tie!** Both rolled `{s1}`."
            self.finished = True
            self._attach_postgame_buttons(row=1)
        else:
            if not (self.p1_locked and self.p2_locked):
                return
            s1 = sum(self.p1_dice)
            s2 = sum(self.p2_dice)
            if s1 > s2:
                self.summary = f"🏆 **{self.p1.mention} wins!** (`{s1}` vs `{s2}`)"
            elif s2 > s1:
                self.summary = f"🏆 **{self.p2.mention} wins!** (`{s2}` vs `{s1}`)"
            else:
                self.summary = f"🤝 **Draw!** Both rolled `{s1}`."
            self.finished = True
            self._attach_postgame_buttons(row=1)

    def build_embed(self) -> discord.Embed:
        if self.p2 is None:
            desc = (
                f"**{self.p1.display_name}:** {self._fmt_dice(self.p1_dice)}\n"
                f"**House:** {self._fmt_dice(self.house_dice, hide=not self.finished)}\n\n"
                f"{self.summary if self.finished else '*Keep your roll or use your 1 reroll to beat the House!*'}"
            )
            return make_embed("🎲 High-Low Dice (2d6)", desc, XM_SUCCESS if self.finished else XM_PRIMARY)

        p1_state = "✅ Locked" if self.p1_locked else ("🎲 Rerolled" if self.p1_rerolled else "⏳ Deciding")
        p2_state = "✅ Locked" if self.p2_locked else ("🎲 Rerolled" if self.p2_rerolled else "⏳ Deciding")
        desc = (
            f"**{self.p1.display_name}** ({p1_state}): {self._fmt_dice(self.p1_dice, hide=not self.finished)}\n"
            f"**{self.p2.display_name}** ({p2_state}): {self._fmt_dice(self.p2_dice, hide=not self.finished)}\n\n"
            f"{self.summary if self.finished else '*Click Check My Dice to peek privately, then Reroll Once or Lock In!*'}"
        )
        return make_embed("🎲 High-Low Dice Duel (2d6)", desc, XM_SUCCESS if self.finished else XM_PRIMARY)

    @discord.ui.button(label="Check My Dice", emoji="👀", style=discord.ButtonStyle.secondary, row=0)
    async def peek_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        uid = interaction.user.id
        if uid == self.p1.id:
            await _safe_send_ephemeral(interaction, f"Your current roll: {self._fmt_dice(self.p1_dice)}")
        elif self.p2 and uid == self.p2.id:
            await _safe_send_ephemeral(interaction, f"Your current roll: {self._fmt_dice(self.p2_dice)}")
        else:
            await _safe_send_ephemeral(interaction, "You are not a player in this dice game.")

    @discord.ui.button(label="Reroll Once", emoji="🎲", style=discord.ButtonStyle.primary, row=0)
    async def reroll_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        if self.finished:
            await _safe_send_ephemeral(interaction, "This dice game is already over.")
            return
        uid = interaction.user.id
        if uid == self.p1.id:
            if self.p1_locked:
                await _safe_send_ephemeral(interaction, "You already locked in your roll.")
                return
            if self.p1_rerolled:
                await _safe_send_ephemeral(interaction, "You already used your 1 reroll! Click **Lock In**.")
                return
            self.p1_dice = [random.randint(1, 6), random.randint(1, 6)]
            self.p1_rerolled = True
            self.p1_locked = True
            await _safe_send_ephemeral(interaction, f"Rerolled & locked: {self._fmt_dice(self.p1_dice)}")
        elif self.p2 and uid == self.p2.id:
            if self.p2_locked:
                await _safe_send_ephemeral(interaction, "You already locked in your roll.")
                return
            if self.p2_rerolled:
                await _safe_send_ephemeral(interaction, "You already used your 1 reroll! Click **Lock In**.")
                return
            self.p2_dice = [random.randint(1, 6), random.randint(1, 6)]
            self.p2_rerolled = True
            self.p2_locked = True
            await _safe_send_ephemeral(interaction, f"Rerolled & locked: {self._fmt_dice(self.p2_dice)}")
        else:
            await _safe_send_ephemeral(interaction, "You are not a player in this dice game.")
            return

        self._resolve_if_ready()
        if self.message is not None:
            try:
                await self.message.edit(embed=self.build_embed(), view=self)
            except discord.HTTPException:
                pass

    @discord.ui.button(label="Lock In", emoji="✅", style=discord.ButtonStyle.success, row=0)
    async def lock_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        if self.finished:
            await _safe_send_ephemeral(interaction, "This dice game is already over.")
            return
        uid = interaction.user.id
        if uid == self.p1.id:
            if self.p1_locked:
                await _safe_send_ephemeral(interaction, "Your roll is already locked in.")
                return
            self.p1_locked = True
        elif self.p2 and uid == self.p2.id:
            if self.p2_locked:
                await _safe_send_ephemeral(interaction, "Your roll is already locked in.")
                return
            self.p2_locked = True
        else:
            await _safe_send_ephemeral(interaction, "You are not a player in this dice game.")
            return

        self._resolve_if_ready()
        await interaction.response.edit_message(embed=self.build_embed(), view=self)


# ---------------------------------------------------------------------------
# 9. Number Guess Race (1–100 Higher/Lower Duel or Solo 7-Try Challenge)
# ---------------------------------------------------------------------------

class NumberGuessModal(discord.ui.Modal, title="Guess Secret Number (1–100)"):
    guess_input = discord.ui.TextInput(
        label="Enter an integer from 1 to 100",
        placeholder="50",
        min_length=1,
        max_length=3,
        required=True,
    )

    def __init__(self, game: "NumberGuessView"):
        super().__init__()
        self.game = game

    async def on_submit(self, interaction: discord.Interaction):
        await self.game.handle_guess(interaction, self.guess_input.value)


class NumberGuessView(BaseMinigameView):
    def __init__(self, p1: discord.abc.User, p2: discord.abc.User | None):
        super().__init__(p1, p2, "numberguess", timeout=300)
        self.secret = random.randint(1, 100)
        self.p1_turn = True
        self.max_solo_tries = 7
        self.history: list[str] = []
        self.finished = False
        self.summary = ""

    @property
    def current_player(self) -> discord.abc.User:
        if self.p2 is None:
            return self.p1
        return self.p1 if self.p1_turn else self.p2

    def build_embed(self) -> discord.Embed:
        recent = "\n".join(self.history[-8:]) if self.history else "*No guesses yet.*"
        if self.finished:
            return make_embed(
                "🔢 Number Guess (1–100) — Complete",
                f"{self.summary}\n\n**Recent Guesses:**\n{recent}",
                XM_SUCCESS,
            )
        if self.p2 is None:
            left = self.max_solo_tries - len(self.history)
            return make_embed(
                "🔢 Number Guess (1–100 Solo)",
                f"**Player:** {self.p1.mention}\n"
                f"**Attempts Remaining:** `{left}/{self.max_solo_tries}`\n\n"
                f"**Guess Log:**\n{recent}",
                XM_PRIMARY,
            )
        return make_embed(
            "🔢 Number Guess Race (1–100)",
            f"**Player 1:** {self.p1.mention}\n"
            f"**Player 2:** {self.p2.mention}\n"
            f"**Turn:** {self.current_player.mention}\n\n"
            f"**Guess Log:**\n{recent}",
            XM_PRIMARY,
        )

    async def handle_guess(self, interaction: discord.Interaction, raw: str):
        if self.finished:
            await _safe_send_ephemeral(interaction, "This Number Guess game has already ended.")
            return
        if interaction.user.id != self.current_player.id:
            await _safe_send_ephemeral(interaction, f"Wait for {self.current_player.mention}'s turn.")
            return
        cleaned = raw.strip()
        if not cleaned.isdigit() or not (1 <= int(cleaned) <= 100):
            await _safe_send_ephemeral(interaction, "Enter a whole number between `1` and `100`.")
            return

        val = int(cleaned)
        if val == self.secret:
            self.history.append(f"🎯 **{interaction.user.display_name}:** `{val}` — **EXACT MATCH!**")
            self.finished = True
            self.summary = f"🏆 **{interaction.user.mention}** cracked the secret number **`{self.secret}`**!"
            self._attach_postgame_buttons(row=1)
        else:
            hint = "Higher ⬆️" if val < self.secret else "Lower ⬇️"
            self.history.append(f"• **{interaction.user.display_name}:** `{val}` → {hint}")
            if self.p2 is None and len(self.history) >= self.max_solo_tries:
                self.finished = True
                self.summary = f"💥 Out of attempts! The secret number was **`{self.secret}`**."
                self._attach_postgame_buttons(row=1)
            elif self.p2 is not None:
                self.p1_turn = not self.p1_turn

        await interaction.response.edit_message(embed=self.build_embed(), view=self)

    @discord.ui.button(label="Make Guess", emoji="🔢", style=discord.ButtonStyle.primary, row=0)
    async def guess_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        if self.finished:
            await _safe_send_ephemeral(interaction, "This game is already finished.")
            return
        if interaction.user.id != self.current_player.id:
            await _safe_send_ephemeral(interaction, f"It is {self.current_player.mention}'s turn.")
            return
        await interaction.response.send_modal(NumberGuessModal(self))


# ---------------------------------------------------------------------------
# Lobby ("Wait for Player 2 to join" + P1-Only Game Menu)
# ---------------------------------------------------------------------------

async def _launch_game_on_message(
    interaction: discord.Interaction,
    p1: discord.abc.User,
    p2: discord.abc.User | None,
    game_key: str,
) -> bool:
    if game_key in TWO_PLAYER_ONLY_GAMES and p2 is None:
        await _safe_send_ephemeral(
            interaction,
            f"**{_game_title(game_key)}** requires Player 2 before starting.",
        )
        return False

    if p2 is not None and p2.id == p1.id and game_key in TWO_PLAYER_ONLY_GAMES:
        await _safe_send_ephemeral(
            interaction,
            "Player 1 and Player 2 must be different users for this game.",
        )
        return False

    view: BaseMinigameView
    if game_key == "rps":
        assert p2 is not None
        view = RPSMatchView(p1, p2)
    elif game_key == "coinflip":
        view = CoinflipView(p1, p2)
    elif game_key == "blackjack":
        view = BlackjackView(p1, p2)
    elif game_key == "chess":
        assert p2 is not None
        view = ChessMatchView(p1, p2)
    elif game_key == "tictactoe":
        assert p2 is not None
        view = TicTacToeView(p1, p2)
    elif game_key in {"connect4", "connect6", "connect8"}:
        assert p2 is not None
        view = ConnectNView(p1, p2, game_key=game_key)
    elif game_key == "battleship":
        assert p2 is not None
        view = BattleshipView(p1, p2)
    elif game_key == "dice":
        view = HighLowDiceView(p1, p2)
    elif game_key == "numberguess":
        view = NumberGuessView(p1, p2)
    else:
        await _safe_send_ephemeral(interaction, f"Unsupported game `{game_key}`.")
        return False

    embed = view.build_embed()  # type: ignore[attr-defined]
    if interaction.response.is_done():
        msg = await interaction.edit_original_response(embed=embed, view=view)
    else:
        await interaction.response.edit_message(embed=embed, view=view)
        msg = interaction.message
    view.message = msg
    return True


class GameSelectMenu(discord.ui.Select["MinigameLobbyView"]):
    def __init__(self, has_p2: bool):
        options = [
            discord.SelectOption(
                label=_game_title(g),
                value=g,
                description="2 players required" if (g in TWO_PLAYER_ONLY_GAMES and not has_p2) else "Ready to play",
            )
            for g in GAME_KEYS
        ]
        super().__init__(
            placeholder="Player 1: Select a minigame from the menu...",
            min_values=1,
            max_values=1,
            options=options,
            row=0,
        )

    async def callback(self, interaction: discord.Interaction):
        lobby = self.view
        assert lobby is not None
        if interaction.user.id != lobby.p1.id:
            await _safe_send_ephemeral(
                interaction,
                f"Only Player 1 ({lobby.p1.mention}) can choose a game from the menu.",
            )
            return

        selected_game = self.values[0]
        started = await _launch_game_on_message(interaction, lobby.p1, lobby.p2, selected_game)
        if started:
            lobby.stop()


class MinigameLobbyView(discord.ui.View):
    def __init__(
        self,
        p1: discord.abc.User,
        p2: discord.abc.User | None = None,
        preselected_game: str | None = None,
    ):
        super().__init__(timeout=300)
        self.p1 = p1
        self.p2 = p2
        self.preselected_game = preselected_game
        self.closed = False
        self.message: discord.Message | None = None
        self._rebuild_ui()

    def _rebuild_ui(self):
        self.clear_items()
        if self.closed:
            return

        if self.p2 is None:
            join_btn = discord.ui.Button(
                label="Join as Player 2",
                emoji="🎮",
                style=discord.ButtonStyle.success,
                row=0,
            )
            join_btn.callback = self._on_join
            self.add_item(join_btn)

            cancel_btn = discord.ui.Button(
                label="Cancel Lobby",
                style=discord.ButtonStyle.danger,
                row=0,
            )
            cancel_btn.callback = self._on_cancel
            self.add_item(cancel_btn)
        else:
            self.add_item(GameSelectMenu(has_p2=True))
            leave_btn = discord.ui.Button(
                label="Cancel Match",
                style=discord.ButtonStyle.danger,
                row=1,
            )
            leave_btn.callback = self._on_cancel
            self.add_item(leave_btn)

    def build_embed(self) -> discord.Embed:
        if self.closed:
            return make_embed("🎮 Minigame Lobby Closed", "This lobby was cancelled.", XM_ERROR)

        if self.p2 is None:
            queued_note = (
                f"**Queued Game:** **{_game_title(self.preselected_game)}**\n"
                if self.preselected_game
                else ""
            )
            return make_embed(
                "🎮 Minigame Lobby — Waiting for Player 2",
                f"**Player 1:** {self.p1.mention}\n"
                f"**Player 2:** *Waiting for Player 2 to join...*\n"
                f"{queued_note}\n"
                f"Click **Join as Player 2** below to enter the match.",
                XM_PRIMARY,
            )

        return make_embed(
            "🎮 Minigame Lobby Ready",
            f"**Player 1:** {self.p1.mention} *(Game Selector)*\n"
            f"**Player 2:** {self.p2.mention} *(Joined)*\n\n"
            f"{self.p1.mention}, choose a game from the **menu** below to start!",
            XM_SUCCESS,
        )

    async def _on_join(self, interaction: discord.Interaction):
        if self.closed:
            await _safe_send_ephemeral(interaction, "This lobby is closed.")
            return
        if interaction.user.id == self.p1.id:
            await _safe_send_ephemeral(interaction, "You are already Player 1! Wait for another user to join.")
            return
        if self.p2 is not None:
            await _safe_send_ephemeral(interaction, f"{self.p2.mention} has already joined as Player 2.")
            return

        self.p2 = interaction.user
        if self.preselected_game is not None:
            started = await _launch_game_on_message(interaction, self.p1, self.p2, self.preselected_game)
            if started:
                self.stop()
                return

        self._rebuild_ui()
        await interaction.response.edit_message(embed=self.build_embed(), view=self)

    async def _on_cancel(self, interaction: discord.Interaction):
        allowed = {self.p1.id} | ({self.p2.id} if self.p2 else set())
        if interaction.user.id not in allowed:
            await _safe_send_ephemeral(interaction, "Only players in this match can cancel it.")
            return
        self.closed = True
        self._rebuild_ui()
        await interaction.response.edit_message(embed=self.build_embed(), view=self)
        self.stop()

    async def on_timeout(self):
        self.closed = True
        self._rebuild_ui()
        if self.message is not None:
            try:
                await self.message.edit(
                    embed=make_embed("🎮 Minigame Lobby Expired", "Lobby timed out due to inactivity.", XM_ERROR),
                    view=self,
                )
            except discord.HTTPException:
                pass


# ---------------------------------------------------------------------------
# User Resolver & Command Entrypoints (!minigame & /minigame)
# ---------------------------------------------------------------------------

async def _resolve_user(
    bot: commands.Bot, raw: str | None, guild: discord.Guild | None
) -> tuple[discord.abc.User | None, str | None]:
    if not raw:
        return None, None
    token = raw.strip().lstrip("<@!").rstrip(">")
    if token.isdigit():
        uid = int(token)
        if guild:
            member = guild.get_member(uid)
            if member:
                return member, None
            try:
                return await guild.fetch_member(uid), None
            except discord.NotFound:
                pass
        cached = bot.get_user(uid)
        if cached:
            return cached, None
        try:
            return await bot.fetch_user(uid), None
        except discord.NotFound:
            return None, f"No user found matching `{raw}`."

    needle = raw.strip().lower().lstrip("@")
    if guild:
        for m in guild.members:
            if (
                m.name.lower() == needle
                or m.display_name.lower() == needle
                or (m.global_name and m.global_name.lower() == needle)
            ):
                return m, None
        try:
            matches = await guild.query_members(query=needle, limit=10)
            for m in matches:
                if (
                    m.name.lower() == needle
                    or m.display_name.lower() == needle
                    or (m.global_name and m.global_name.lower() == needle)
                ):
                    return m, None
        except Exception:
            pass

    for u in bot.users:
        if u.name.lower() == needle or (u.global_name and u.global_name.lower() == needle):
            return u, None

    return None, f"Could not find user `{raw}`."


def _build_direct_game(
    p1: discord.abc.User, p2: discord.abc.User | None, game_key: str
) -> tuple[discord.Embed | None, discord.ui.View | None, str | None]:
    if game_key in TWO_PLAYER_ONLY_GAMES and p2 is None:
        # Open a lobby with the chosen game pre-queued so Player 2 can join with 1 click
        lobby = MinigameLobbyView(p1=p1, p2=None, preselected_game=game_key)
        return lobby.build_embed(), lobby, None
    if p2 is not None and p2.id == p1.id and game_key in TWO_PLAYER_ONLY_GAMES:
        return None, None, "Choose another user to play against."

    if game_key == "rps":
        assert p2 is not None
        view = RPSMatchView(p1, p2)
        return view.build_embed(), view, None
    if game_key == "coinflip":
        view = CoinflipView(p1, p2)
        return view.build_embed(), view, None
    if game_key == "blackjack":
        view = BlackjackView(p1, p2)
        return view.build_embed(), view, None
    if game_key == "chess":
        assert p2 is not None
        view = ChessMatchView(p1, p2)
        return view.build_embed(), view, None
    if game_key == "tictactoe":
        assert p2 is not None
        view = TicTacToeView(p1, p2)
        return view.build_embed(), view, None
    if game_key in {"connect4", "connect6", "connect8"}:
        assert p2 is not None
        view = ConnectNView(p1, p2, game_key=game_key)
        return view.build_embed(), view, None
    if game_key == "battleship":
        assert p2 is not None
        view = BattleshipView(p1, p2)
        return view.build_embed(), view, None
    if game_key == "dice":
        view = HighLowDiceView(p1, p2)
        return view.build_embed(), view, None
    if game_key == "numberguess":
        view = NumberGuessView(p1, p2)
        return view.build_embed(), view, None
    return None, None, "Unknown game."


class Minigame(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @commands.command(name="minigame", aliases=["mg", "games"])
    @commands.check(_prefix_minigame_check)
    async def minigame_prefix(
        self,
        ctx: commands.Context,
        game: str | None = None,
        *,
        user: str | None = None,
    ):
        """Open a minigame lobby or start a specific minigame (!minigame [game] [user])."""
        opponent: discord.abc.User | None = None
        if user:
            opponent, err = await _resolve_user(self.bot, user, ctx.guild)
            if err:
                await ctx.send(embed=make_embed("User Not Found", err, XM_WARNING))
                return

        if game is None:
            lobby = MinigameLobbyView(p1=ctx.author, p2=opponent)
            sent = await ctx.send(embed=lobby.build_embed(), view=lobby)
            lobby.message = sent
            return

        game_key = _normalize_game_key(game)
        if game_key is None:
            # Allow `!minigame @user` shorthand if first token is a user
            maybe_user, _ = await _resolve_user(self.bot, game, ctx.guild)
            if maybe_user is not None:
                lobby = MinigameLobbyView(p1=ctx.author, p2=maybe_user)
                sent = await ctx.send(embed=lobby.build_embed(), view=lobby)
                lobby.message = sent
                return
            games_str = ", ".join(f"`{g}`" for g in GAME_KEYS)
            await ctx.send(
                embed=make_embed(
                    "Invalid Minigame",
                    f"`{game}` is not a valid game.\n**Games:** {games_str}\n"
                    f"Or run `!minigame` alone to open the lobby.",
                    XM_WARNING,
                )
            )
            return

        embed, view, err = _build_direct_game(ctx.author, opponent, game_key)
        if err or embed is None:
            await ctx.send(embed=make_embed("Cannot Start Game", err or "Unable to start.", XM_WARNING))
            return

        sent = await ctx.send(embed=embed, view=view)
        if hasattr(view, "message"):
            view.message = sent  # type: ignore[attr-defined]

    @app_commands.command(
        name="minigame",
        description="Open a minigame lobby or start a minigame with another player.",
    )
    @app_commands.allowed_installs(guilds=True, users=True)
    @app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
    @app_commands.describe(
        game="Optional game to launch directly (leave blank to open lobby & wait for Player 2)",
        player="Optional Player 2 to invite/play with",
    )
    @app_commands.choices(
        game=[app_commands.Choice(name=_game_title(g), value=g) for g in GAME_KEYS]
    )
    async def minigame_slash(
        self,
        interaction: discord.Interaction,
        game: app_commands.Choice[str] | None = None,
        player: discord.User | None = None,
    ):
        uid = _get_interaction_user_id(interaction)
        allowed, reason = await _can_use_minigames(self.bot, uid, interaction.guild_id)
        if not allowed:
            await interaction.response.send_message(
                embed=make_embed("Minigames Unavailable", reason or "Access denied.", XM_WARNING),
                ephemeral=True,
            )
            return

        p2_user: discord.abc.User | None = player
        if player is not None and interaction.guild is not None:
            member = interaction.guild.get_member(player.id)
            if member is not None:
                p2_user = member

        if game is None:
            lobby = MinigameLobbyView(p1=interaction.user, p2=p2_user)
            await interaction.response.send_message(embed=lobby.build_embed(), view=lobby)
            lobby.message = await interaction.original_response()
            return

        embed, view, err = _build_direct_game(interaction.user, p2_user, game.value)
        if err or embed is None:
            await interaction.response.send_message(
                embed=make_embed("Cannot Start Game", err or "Unable to start.", XM_WARNING),
                ephemeral=True,
            )
            return

        await interaction.response.send_message(embed=embed, view=view)
        if hasattr(view, "message"):
            view.message = await interaction.original_response()  # type: ignore[attr-defined]

    @minigame_prefix.error
    async def minigame_prefix_error(self, ctx: commands.Context, error):
        if isinstance(error, commands.CheckFailure):
            return
        if isinstance(error, commands.BadArgument):
            await ctx.send(
                embed=make_embed(
                    "Invalid Input",
                    "**Usage:** `!minigame` or `!minigame [game] [user]`",
                    XM_WARNING,
                )
            )
            return
        raise error


async def setup(bot: commands.Bot):
    await bot.add_cog(Minigame(bot))
