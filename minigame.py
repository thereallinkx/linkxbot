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
GAME_KEYS = ["rps", "chess", "blackjack", "coinflip", "connect4", "tictactoe"]
TWO_PLAYER_ONLY_GAMES = {"rps", "chess", "connect4", "tictactoe"}


def _game_title(game: str) -> str:
    return {
        "rps": "Rock Paper Scissors",
        "chess": "Chess",
        "blackjack": "Blackjack",
        "coinflip": "Coinflip",
        "connect4": "Connect 4",
        "tictactoe": "Tic-Tac-Toe",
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
        "bj": "blackjack",
        "21": "blackjack",
        "cf": "coinflip",
        "flip": "coinflip",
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
    if interaction.response.is_done():
        await interaction.followup.send(content, ephemeral=True)
    else:
        await interaction.response.send_message(content, ephemeral=True)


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


class RPSMatchView(discord.ui.View):
    def __init__(self, p1: discord.abc.User, p2: discord.abc.User):
        super().__init__(timeout=300)
        self.p1 = p1
        self.p2 = p2
        self.p1_move: str | None = None
        self.p2_move: str | None = None
        self.phase: Literal["p1_turn", "p2_turn", "done"] = "p1_turn"
        self.message: discord.Message | None = None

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
            for child in self.children:
                if isinstance(child, discord.ui.Button):
                    child.disabled = True
            self.stop()
        try:
            await self.message.edit(embed=self.build_embed(), view=self)
        except discord.HTTPException:
            pass

    @discord.ui.button(label="Choose Move", style=discord.ButtonStyle.primary)
    async def choose_move_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        uid = interaction.user.id
        if self.phase == "p1_turn":
            if uid != self.p1.id:
                await _safe_send_ephemeral(
                    interaction, f"It is {self.p1.mention}'s turn first."
                )
                return
            await interaction.response.send_message(
                "Select your move (only visible to you):",
                view=RPSPrivateChoiceView(self, self.p1, is_p1=True),
                ephemeral=True,
            )
        elif self.phase == "p2_turn":
            if uid != self.p2.id:
                await _safe_send_ephemeral(
                    interaction, f"It is {self.p2.mention}'s turn now."
                )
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

class CoinflipView(discord.ui.View):
    def __init__(self, p1: discord.abc.User, p2: discord.abc.User | None):
        super().__init__(timeout=180)
        self.p1 = p1
        self.p2 = p2
        self.p1_call: Literal["heads", "tails"] | None = None
        self.p2_call: Literal["heads", "tails"] | None = None
        self.outcome: Literal["heads", "tails"] | None = None
        self.message: discord.Message | None = None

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

        for child in self.children:
            if isinstance(child, discord.ui.Button):
                child.disabled = True
        await interaction.response.edit_message(embed=self.build_embed(), view=self)
        self.stop()

    @discord.ui.button(label="Heads", style=discord.ButtonStyle.primary)
    async def heads_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._call_side(interaction, "heads")

    @discord.ui.button(label="Tails", style=discord.ButtonStyle.secondary)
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


class BlackjackView(discord.ui.View):
    def __init__(self, p1: discord.abc.User, p2: discord.abc.User | None):
        super().__init__(timeout=300)
        self.p1 = p1
        self.p2 = p2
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
        self.message: discord.Message | None = None

        if _score_hand(self.p1_hand)[0] == 21:
            self._finish_player_turn("p1")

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
            if isinstance(child, discord.ui.Button):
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
            p2_tag = " *(Turn)*" if not self.p2_done and self.turn_user_id == self.p2.id else (" *(Waiting)*" if not self.p1_done else " *(Done)*")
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

    @discord.ui.button(label="Hit", style=discord.ButtonStyle.success, custom_id="bj_hit")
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
        if self.finished:
            self.stop()

    @discord.ui.button(label="Stand", style=discord.ButtonStyle.secondary, custom_id="bj_stand")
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
        if self.finished:
            self.stop()

    @discord.ui.button(label="Double Down", style=discord.ButtonStyle.primary, custom_id="bj_double")
    async def double_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        if self.finished or self.turn_user_id is None:
            await _safe_send_ephemeral(interaction, "This Blackjack hand is over.")
            return
        if interaction.user.id != self.turn_user_id:
            await _safe_send_ephemeral(interaction, f"Wait for <@{self.turn_user_id}>'s turn.")
            return
        if not self._can_double_current():
            await _safe_send_ephemeral(interaction, "Double Down is only allowed on 9, 10, or 11 with your first two cards.")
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
        if self.finished:
            self.stop()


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


class ChessMatchView(discord.ui.View):
    def __init__(self, white_player: discord.abc.User, black_player: discord.abc.User):
        super().__init__(timeout=900)
        self.white = white_player
        self.black = black_player
        self.engine = pychess.Board() if HAS_PYCHESS else FallbackChessEngine()
        self.status_note = "White to move first."
        self.finished = False
        self.message: discord.Message | None = None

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
            for child in self.children:
                if isinstance(child, discord.ui.Button):
                    child.disabled = True
        await interaction.response.edit_message(embed=self.build_embed(), view=self)
        if self.finished:
            self.stop()

    @discord.ui.button(label="Make Move", style=discord.ButtonStyle.primary)
    async def make_move_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        if self.finished:
            await _safe_send_ephemeral(interaction, "This chess match is already over.")
            return
        if interaction.user.id != self.current_player.id:
            await _safe_send_ephemeral(interaction, f"Wait for {self.current_player.mention} to move.")
            return
        await interaction.response.send_modal(ChessMoveModal(self))

    @discord.ui.button(label="Resign", style=discord.ButtonStyle.danger)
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
        for child in self.children:
            if isinstance(child, discord.ui.Button):
                child.disabled = True
        await interaction.response.edit_message(embed=self.build_embed(), view=self)
        self.stop()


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
            for item in view.children:
                if isinstance(item, discord.ui.Button):
                    item.disabled = True
            await interaction.response.edit_message(
                embed=make_embed(
                    "⭕ Tic-Tac-Toe — Winner!",
                    f"🏆 **{winner.mention} (`{winner_mark}`)** wins!",
                    XM_SUCCESS,
                ),
                view=view,
            )
            view.stop()
            return

        if all(cell is not None for row in view.board for cell in row):
            view.finished = True
            for item in view.children:
                if isinstance(item, discord.ui.Button):
                    item.disabled = True
            await interaction.response.edit_message(
                embed=make_embed("⭕ Tic-Tac-Toe — Draw", "🤝 All 9 squares filled with no winner.", XM_WARNING),
                view=view,
            )
            view.stop()
            return

        view.p1_turn = not view.p1_turn
        await interaction.response.edit_message(embed=view.build_embed(), view=view)


class TicTacToeView(discord.ui.View):
    def __init__(self, p1: discord.abc.User, p2: discord.abc.User):
        super().__init__(timeout=300)
        self.p1 = p1
        self.p2 = p2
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
# 6. Connect 4 (Concrete 6x7 Gravity Drop Turn Flow)
# ---------------------------------------------------------------------------

C4_ROWS = 6
C4_COLS = 7


class C4ColumnButton(discord.ui.Button["Connect4View"]):
    def __init__(self, col: int):
        super().__init__(label=str(col + 1), style=discord.ButtonStyle.secondary, row=0 if col < 5 else 1)
        self.col = col

    async def callback(self, interaction: discord.Interaction):
        view = self.view
        assert view is not None
        if view.finished:
            await _safe_send_ephemeral(interaction, "This Connect 4 match is already finished.")
            return
        if interaction.user.id != view.current_player.id:
            await _safe_send_ephemeral(interaction, f"It is {view.current_player.mention}'s turn.")
            return

        landed_row = None
        for r in range(C4_ROWS - 1, -1, -1):
            if view.grid[r][self.col] is None:
                view.grid[r][self.col] = view.current_disc
                landed_row = r
                break

        if landed_row is None:
            await _safe_send_ephemeral(interaction, f"Column {self.col + 1} is full. Choose another column.")
            return

        if view.check_four(landed_row, self.col, view.current_disc):
            view.finished = True
            for item in view.children:
                if isinstance(item, discord.ui.Button):
                    item.disabled = True
            await interaction.response.edit_message(
                embed=make_embed(
                    "🔴 Connect 4 — Winner!",
                    f"🏆 {view.current_player.mention} ({view.current_disc}) wins!\n\n{view.render_grid()}",
                    XM_SUCCESS,
                ),
                view=view,
            )
            view.stop()
            return

        if all(view.grid[0][c] is not None for c in range(C4_COLS)):
            view.finished = True
            for item in view.children:
                if isinstance(item, discord.ui.Button):
                    item.disabled = True
            await interaction.response.edit_message(
                embed=make_embed("🔴 Connect 4 — Draw", f"🤝 Board is full!\n\n{view.render_grid()}", XM_WARNING),
                view=view,
            )
            view.stop()
            return

        view.p1_turn = not view.p1_turn
        await interaction.response.edit_message(embed=view.build_embed(), view=view)


class Connect4View(discord.ui.View):
    def __init__(self, p1: discord.abc.User, p2: discord.abc.User):
        super().__init__(timeout=420)
        self.p1 = p1
        self.p2 = p2
        self.grid: list[list[str | None]] = [[None for _ in range(C4_COLS)] for _ in range(C4_ROWS)]
        self.p1_turn = True
        self.finished = False

        for c in range(C4_COLS):
            self.add_item(C4ColumnButton(c))

    @property
    def current_player(self) -> discord.abc.User:
        return self.p1 if self.p1_turn else self.p2

    @property
    def current_disc(self) -> str:
        return "🔴" if self.p1_turn else "🟡"

    def check_four(self, r: int, c: int, disc: str) -> bool:
        for dr, dc in ((0, 1), (1, 0), (1, 1), (1, -1)):
            count = 1
            for sign in (1, -1):
                nr, nc = r + sign * dr, c + sign * dc
                while 0 <= nr < C4_ROWS and 0 <= nc < C4_COLS and self.grid[nr][nc] == disc:
                    count += 1
                    nr += sign * dr
                    nc += sign * dc
            if count >= 4:
                return True
        return False

    def render_grid(self) -> str:
        lines = ["".join(cell if cell else "⚫" for cell in row) for row in self.grid]
        lines.append("1️⃣2️⃣3️⃣4️⃣5️⃣6️⃣7️⃣")
        return "\n".join(lines)

    def build_embed(self) -> discord.Embed:
        return make_embed(
            "🔴 Connect 4",
            f"**Player 1 (🔴):** {self.p1.mention}\n"
            f"**Player 2 (🟡):** {self.p2.mention}\n\n"
            f"**Turn:** {self.current_player.mention} ({self.current_disc})\n\n"
            f"{self.render_grid()}",
            XM_PRIMARY,
        )


# ---------------------------------------------------------------------------
# Lobby ("Wait for Player 2 to join" + Game Menu After Join)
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

    view: discord.ui.View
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
    elif game_key == "connect4":
        assert p2 is not None
        view = Connect4View(p1, p2)
    else:
        await _safe_send_ephemeral(interaction, f"Unsupported game `{game_key}`.")
        return False

    embed = view.build_embed()  # type: ignore[attr-defined]
    if interaction.response.is_done():
        msg = await interaction.edit_original_response(embed=embed, view=view)
    else:
        await interaction.response.edit_message(embed=embed, view=view)
        msg = interaction.message
    view.message = msg  # type: ignore[attr-defined]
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
            placeholder="Select a minigame from the menu...",
            min_values=1,
            max_values=1,
            options=options,
            row=0,
        )

    async def callback(self, interaction: discord.Interaction):
        lobby = self.view
        assert lobby is not None
        allowed_ids = {lobby.p1.id}
        if lobby.p2 is not None:
            allowed_ids.add(lobby.p2.id)
        if interaction.user.id not in allowed_ids:
            await _safe_send_ephemeral(interaction, "Only players in this lobby can select the game.")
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
            return make_embed(
                "🎮 Minigame Lobby — Waiting for Player 2",
                f"**Player 1:** {self.p1.mention}\n"
                f"**Player 2:** *Waiting for Player 2 to join...*\n\n"
                f"Click **Join as Player 2** below to enter the match and open the game menu.",
                XM_PRIMARY,
            )

        return make_embed(
            "🎮 Minigame Lobby Ready",
            f"**Player 1:** {self.p1.mention}\n"
            f"**Player 2:** {self.p2.mention} *(Joined)*\n\n"
            f"Choose a game from the **menu** below to start!",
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
        return (
            None,
            None,
            f"**{_game_title(game_key)}** requires a second player. Use `/minigame` to open the lobby and wait for Player 2.",
        )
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
    if game_key == "connect4":
        assert p2 is not None
        view = Connect4View(p1, p2)
        return view.build_embed(), view, None
    return None, None, "Unknown game."


class Minigame(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @commands.command(name="minigame", aliases=["mg"])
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
            maybe_user, u_err = await _resolve_user(self.bot, game, ctx.guild)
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
