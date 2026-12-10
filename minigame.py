from __future__ import annotations

import asyncio
import math
import random
import re
import time
from collections import Counter, defaultdict, deque
from dataclasses import dataclass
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


# ---------------------------------------------------------------------------
# Constants & Configuration
# ---------------------------------------------------------------------------

MODULE_KEY = "minigame"
LEADERBOARD_CHANNEL_ID = 1580615117672808509

MIN_ELO = 0
MAX_ELO = 5000
STARTING_ELO = 0

INACTIVITY_TIMEOUT_SECONDS = 600.0  # 10 minutes
FARM_WINDOW_SECONDS = 240.0  # 4-minute same-opponent rapid-play window
FARM_SAME_OPP_MATCH_THRESHOLD = 5  # 5+ matches vs the SAME opponent in 4 mins triggers penalty
FARM_SAME_OPP_ELO_THRESHOLD = 280  # 280+ Elo farmed from the SAME opponent in 4 mins triggers penalty
FARM_PENALTY_DURATION_SECONDS = 480.0  # 8-minute reduced gain & Elo penalty
FARM_GAIN_MULTIPLIER = 0.35
FARM_FINE_ELO = 35

GAME_KEYS = [
    "connect4",
    "tictactoe",
    "blackjack",
    "numberguess",
    "slots",
    "poker",
    "coinflip",
]
TWO_PLAYER_ONLY_GAMES = {"connect4", "tictactoe"}

CONNECT_THEMES: dict[str, tuple[str, str, str]] = {
    "classic": ("🔴", "🟡", "Red vs Yellow"),
    "neon": ("🔵", "🟠", "Blue vs Orange"),
    "toxic": ("🟣", "🟢", "Purple vs Green"),
    "crimson": ("❤️", "💀", "Crimson vs Skull"),
}

TTT_THEMES: dict[str, tuple[str, str, str]] = {
    "classic": ("X", "O", "Classic X / O"),
    "duel": ("⚔️", "🛡️", "Sword vs Shield"),
    "elements": ("🔥", "❄️", "Fire vs Ice"),
}

COL_ICONS = ["1️⃣", "2️⃣", "3️⃣", "4️⃣", "5️⃣", "6️⃣", "7️⃣", "8️⃣", "9️⃣", "🔟", "🇦", "🇧", "🇨", "🇩"]
SUITS = ["♠", "♥", "♦", "♣"]
RANKS = ["2", "3", "4", "5", "6", "7", "8", "9", "10", "J", "Q", "K", "A"]
SLOT_SYMBOLS = ["🍒", "🍋", "🍇", "🔔", "💎", "7️⃣"]
SLOT_WEIGHTS = [30, 26, 20, 12, 8, 4]
POKER_RANK_ORDER = {
    "2": 2, "3": 3, "4": 4, "5": 5, "6": 6, "7": 7,
    "8": 8, "9": 9, "10": 10, "J": 11, "Q": 12, "K": 13, "A": 14,
}
POKER_HAND_NAMES = {
    9: "Five of a Kind",
    8: "Straight Flush",
    7: "Four of a Kind",
    6: "Full House",
    5: "Flush",
    4: "Straight",
    3: "Three of a Kind",
    2: "Two Pair",
    1: "One Pair",
    0: "High Card",
}

_LB_LOCK = asyncio.Lock()


# ---------------------------------------------------------------------------
# Anti-Farming Tracker (Same-Opponent Pair Detection)
# ---------------------------------------------------------------------------

@dataclass
class _FarmTracker:
    pair_match_times: dict[tuple[int, int], deque[float]]
    pair_recent_gains: dict[tuple[int, int], deque[tuple[float, int]]]
    penalty_until: dict[int, float]
    streak_opponent: dict[int, tuple[int, int, float]]  # user_id -> (opp_id, streak_count, last_time)

    def __init__(self) -> None:
        self.pair_match_times = defaultdict(deque)
        self.pair_recent_gains = defaultdict(deque)
        self.penalty_until = {}
        self.streak_opponent = {}

    def _prune_pair(self, pair_key: tuple[int, int], now: float) -> None:
        mt = self.pair_match_times[pair_key]
        while mt and now - mt[0] > FARM_WINDOW_SECONDS:
            mt.popleft()
        rg = self.pair_recent_gains[pair_key]
        while rg and now - rg[0][0] > FARM_WINDOW_SECONDS:
            rg.popleft()

    def is_penalized(self, user_id: int, now: float | None = None) -> bool:
        t = now if now is not None else time.monotonic()
        return t < self.penalty_until.get(user_id, 0.0)

    def penalty_remaining_sec(self, user_id: int, now: float | None = None) -> int:
        t = now if now is not None else time.monotonic()
        rem = self.penalty_until.get(user_id, 0.0) - t
        return max(0, int(math.ceil(rem)))

    def record_pair_activity(
        self,
        user_id: int,
        opponent_id: int,
        proposed_gain: int,
        now: float | None = None,
    ) -> tuple[int, str | None]:
        """
        Tracks matches strictly per (user_id, opponent_id) pair so playing varied
        opponents never triggers false alarms. Only triggers anti-farming if the
        exact same two users rapidly spam matches/Elo together.
        """
        t = now if now is not None else time.monotonic()
        pair_key = (user_id, opponent_id)
        self._prune_pair(pair_key, t)

        mt = self.pair_match_times[pair_key]
        mt.append(t)

        # Update consecutive same-opponent streak
        prev_opp, prev_streak, prev_time = self.streak_opponent.get(user_id, (-1, 0, 0.0))
        if prev_opp == opponent_id and (t - prev_time) < 180.0:
            streak = prev_streak + 1
        else:
            streak = 1
        self.streak_opponent[user_id] = (opponent_id, streak, t)

        # Passive tracking for loser (no Elo gained)
        if proposed_gain <= 0:
            if len(mt) >= FARM_SAME_OPP_MATCH_THRESHOLD and not self.is_penalized(user_id, t):
                self.penalty_until[user_id] = t + FARM_PENALTY_DURATION_SECONDS
            return 0, None

        adjusted_gain = max(1, proposed_gain)
        notes: list[str] = []

        # Gentle damper only on 3+ consecutive rapid rematches vs the exact same opponent
        if streak >= 3:
            adjusted_gain = max(1, round(adjusted_gain * 0.7))
            notes.append(f"same-opponent streak damper ({streak}x)")

        # If currently under a farming penalty, cut Elo gain
        if self.is_penalized(user_id, t):
            adjusted_gain = max(1, round(adjusted_gain * FARM_GAIN_MULTIPLIER))
            rem_min = max(1, math.ceil(self.penalty_remaining_sec(user_id, t) / 60))
            notes.append(f"anti-farm reduced gain ({rem_min}m left)")

        rg = self.pair_recent_gains[pair_key]
        rg.append((t, adjusted_gain))
        pair_window_gain = sum(g for _, g in rg)

        # Only trigger anti-farm when the SAME pair farms repeatedly
        if len(mt) >= FARM_SAME_OPP_MATCH_THRESHOLD or pair_window_gain >= FARM_SAME_OPP_ELO_THRESHOLD:
            already_active = self.is_penalized(user_id, t)
            self.penalty_until[user_id] = max(
                self.penalty_until.get(user_id, 0.0),
                t + FARM_PENALTY_DURATION_SECONDS,
            )
            if not already_active:
                fine_applied = min(adjusted_gain + FARM_FINE_ELO, FARM_FINE_ELO)
                final_gain = adjusted_gain - fine_applied
                notes.append(
                    f"⚠️ **Anti-Farm Triggered:** Repeated rapid matches vs <@{opponent_id}> — "
                    f"`-{fine_applied}` Elo penalty & **0.35x** Elo gain for **8m**."
                )
                return final_gain, " • ".join(notes)

        return adjusted_gain, (" • ".join(notes) if notes else None)


_FARM_TRACKER = _FarmTracker()


# ---------------------------------------------------------------------------
# Display & Permission Helpers
# ---------------------------------------------------------------------------

def _game_title(game: str) -> str:
    return {
        "connect4": "Connect 4",
        "tictactoe": "Tic-Tac-Toe",
        "blackjack": "Blackjack",
        "numberguess": "Number Guess",
        "slots": "Slots",
        "poker": "Poker (5-Card Draw)",
        "coinflip": "Coinflip",
    }.get(game.lower(), game.title())


def _game_emoji(game: str) -> str:
    return {
        "connect4": "🔴",
        "tictactoe": "⭕",
        "blackjack": "🃏",
        "numberguess": "🔢",
        "slots": "🎰",
        "poker": "♠️",
        "coinflip": "🪙",
    }.get(game.lower(), "🎮")


async def _can_use_minigames(
    bot: commands.Bot, user_id: int | None, guild_id: int | None
) -> tuple[bool, str | None]:
    if _is_owner_id(user_id):
        return True, None
    if await is_module_locked(bot, MODULE_KEY):
        return False, f"The **`{_format_module_display_name(MODULE_KEY)}`** module is currently locked."
    if guild_id is None or await is_server_approved(bot, guild_id):
        return True, None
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


# ---------------------------------------------------------------------------
# Elo & Channel Leaderboard (0 -> 5000, Competitive 1v1 Only)
# ---------------------------------------------------------------------------

@dataclass
class PlayerStats:
    user_id: int
    display_label: str
    elo: int = STARTING_ELO
    wins: int = 0
    losses: int = 0

    @property
    def total_games(self) -> int:
        return self.wins + self.losses

    @property
    def win_rate(self) -> float:
        if self.total_games == 0:
            return 0.0
        return (self.wins / self.total_games) * 100.0


def _elo_to_rank(elo: int) -> str:
    elo = max(MIN_ELO, min(MAX_ELO, elo))
    if elo >= 4400:
        return "grandmaster"
    if elo >= 3600:
        return "master"
    tiers = [
        (2800, 3600, "diamond"),
        (2000, 2800, "platinum"),
        (1400, 2000, "gold"),
        (800, 1400, "silver"),
        (0, 800, "bronze"),
    ]
    for low, high, name in tiers:
        if low <= elo < high:
            span = (high - low) / 3.0
            if elo < low + span:
                div = "1"
            elif elo < low + 2 * span:
                div = "2"
            else:
                div = "3"
            return f"{name} {div}"
    return "bronze 1"


def _rank_badge(rank_str: str) -> str:
    r = rank_str.lower()
    if r.startswith("grandmaster"):
        return "👑"
    if r.startswith("master"):
        return "🔮"
    if r.startswith("diamond"):
        return "💎"
    if r.startswith("platinum"):
        return "💠"
    if r.startswith("gold"):
        return "🥇"
    if r.startswith("silver"):
        return "🥈"
    return "🥉"


def _format_lobby_player_card(stat: PlayerStats, rank_pos: int | None = None) -> str:
    rank_name = _elo_to_rank(stat.elo)
    badge = _rank_badge(rank_name)
    pos_str = f"`#{rank_pos}`" if rank_pos is not None else "`Unranked`"
    farm_tag = ""
    if _FARM_TRACKER.is_penalized(stat.user_id):
        mins = max(1, math.ceil(_FARM_TRACKER.penalty_remaining_sec(stat.user_id) / 60))
        farm_tag = f"\n⚠️ *Farm penalty: `{mins}m` left*"
    return (
        f"{badge} **{rank_name.title()}** ({pos_str})\n"
        f"⚡ **Elo:** `{stat.elo:,} / {MAX_ELO:,}`\n"
        f"📊 **Record:** `{stat.wins}W - {stat.losses}L` (`{stat.win_rate:.0f}%`){farm_tag}"
    )


def _compute_1v1_elo_deltas(
    winner_elo: int, loser_elo: int, difficulty_mult: float
) -> tuple[int, int]:
    """
    Dynamic 1v1 Elo progression (0 -> 5000) designed for active leaderboard movement:
    - Harder rules/presets strongly boost winner Elo gains (up to 3.0x).
    - Generous gains AND meaningful losses so rankings actually shift up and down.
    """
    mult = max(0.9, min(3.0, difficulty_mult))
    # Amplify difficulty bonus for harder matches
    effective_gain_mult = 1.0 + (mult - 1.0) * 1.45 if mult > 1.0 else mult

    expected_win = 1.0 / (1.0 + math.pow(10.0, (loser_elo - winner_elo) / 500.0))

    if winner_elo < 1500:
        climb_factor = 1.45
    elif winner_elo < 4000:
        climb_factor = 1.15
    else:
        climb_factor = max(0.45, (MAX_ELO - winner_elo) / 1000.0)

    k_win = 74.0 * effective_gain_mult * climb_factor
    min_gain = max(24, round(24 * effective_gain_mult))
    raw_gain = max(min_gain, round(k_win * (1.0 - expected_win)))

    # Meaningful Elo loss so leaderboard fluctuates both ways
    rookie_shield = 0.65 if loser_elo < 300 else (0.85 if loser_elo < 800 else 1.0)
    k_loss = 52.0 * rookie_shield * (1.0 + (mult - 1.0) * 0.35)
    min_loss = 10 if loser_elo < 300 else 18
    raw_loss = max(min_loss, round(k_loss * (1.0 - expected_win))) if loser_elo > 0 else 0

    new_winner = min(MAX_ELO, winner_elo + raw_gain)
    new_loser = max(MIN_ELO, loser_elo - raw_loss)
    return new_winner - winner_elo, new_loser - loser_elo


_LB_LINE_RE = re.compile(
    r"^(?:<@!?(?P<uid>\d+)>|(?P<raw_user>.+?))\s*(?:-\s*)?(?P<elo>\d+)\s*elo\b.*?"
    r"-\s*(?P<wins>\d+)\s*wins?\s*-\s*(?P<losses>\d+)\s*los(?:es|ses)\b",
    re.IGNORECASE,
)


def _parse_leaderboard_text(content: str) -> dict[int, PlayerStats]:
    stats: dict[int, PlayerStats] = {}
    for line in content.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        m = _LB_LINE_RE.match(line)
        if not m or not m.group("uid"):
            continue
        uid = int(m.group("uid"))
        stats[uid] = PlayerStats(
            user_id=uid,
            display_label=f"<@{uid}>",
            elo=max(MIN_ELO, min(MAX_ELO, int(m.group("elo")))),
            wins=int(m.group("wins")),
            losses=int(m.group("losses")),
        )
    return stats


def _render_leaderboard_text(stats_map: dict[int, PlayerStats]) -> str:
    ordered = sorted(
        stats_map.values(),
        key=lambda s: (-s.elo, -s.wins, s.losses, s.user_id),
    )
    lines = ["# Leaderboard"]
    if not ordered:
        lines.append("*No competitive matches recorded yet. Everyone starts at 0 elo — win 1v1s to climb to 5000!*")
        return "\n".join(lines)

    for entry in ordered[:45]:
        rank_name = _elo_to_rank(entry.elo)
        max_tag = " (5k is max)" if entry.elo >= MAX_ELO else ""
        lines.append(
            f"<@{entry.user_id}> - {entry.elo} elo{max_tag} - {rank_name} - {entry.wins} wins - {entry.losses} loses"
        )
    return "\n".join(lines)


async def _get_leaderboard_channel(bot: commands.Bot) -> discord.TextChannel | None:
    ch = bot.get_channel(LEADERBOARD_CHANNEL_ID)
    if isinstance(ch, discord.TextChannel):
        return ch
    try:
        fetched = await bot.fetch_channel(LEADERBOARD_CHANNEL_ID)
        if isinstance(fetched, discord.TextChannel):
            return fetched
    except Exception:
        pass
    return None


async def _load_channel_leaderboard(
    bot: commands.Bot | None,
) -> tuple[discord.TextChannel | None, discord.Message | None, dict[int, PlayerStats]]:
    if bot is None:
        return None, None, {}
    channel = await _get_leaderboard_channel(bot)
    if channel is None:
        return None, None, {}

    target_msg: discord.Message | None = None
    merged: dict[int, PlayerStats] = {}
    try:
        async for msg in channel.history(limit=25, oldest_first=False):
            if "# Leaderboard" in msg.content or " elo " in msg.content.lower():
                for uid, st in _parse_leaderboard_text(msg.content).items():
                    if uid not in merged:
                        merged[uid] = st
                if bot.user and msg.author.id == bot.user.id and target_msg is None:
                    target_msg = msg
    except Exception:
        pass

    return channel, target_msg, merged


def _get_player_stat_and_rank(
    stats_map: dict[int, PlayerStats], user_id: int
) -> tuple[PlayerStats, int | None]:
    ordered = sorted(
        stats_map.values(),
        key=lambda s: (-s.elo, -s.wins, s.losses, s.user_id),
    )
    for idx, entry in enumerate(ordered, start=1):
        if entry.user_id == user_id:
            return entry, idx
    return PlayerStats(user_id=user_id, display_label=f"<@{user_id}>", elo=STARTING_ELO), None


async def record_competitive_outcome(
    bot: commands.Bot | None,
    p1: discord.abc.User,
    p2: discord.abc.User | None,
    winner: discord.abc.User | None,
    loser: discord.abc.User | None,
    difficulty_mult: float = 1.0,
) -> str:
    """
    Solo matches (p2 is None) award or deduct 0 Elo.
    Competitive 1v1 matches update Elo and check same-opponent farming.
    """
    if p2 is None:
        return "\n🎮 *Casual/Solo match — Elo only changes in competitive 1v1 matches.*"

    if winner is None or loser is None or winner.id == loser.id:
        return "\n🤝 *Draw — no Elo changed.*"

    if bot is None:
        return ""

    async with _LB_LOCK:
        channel, target_msg, stats_map = await _load_channel_leaderboard(bot)
        w_stat = stats_map.get(winner.id) or PlayerStats(winner.id, f"<@{winner.id}>", elo=STARTING_ELO)
        l_stat = stats_map.get(loser.id) or PlayerStats(loser.id, f"<@{loser.id}>", elo=STARTING_ELO)

        base_gain, base_loss = _compute_1v1_elo_deltas(w_stat.elo, l_stat.elo, difficulty_mult)
        final_gain, farm_note = _FARM_TRACKER.record_pair_activity(
            user_id=winner.id,
            opponent_id=loser.id,
            proposed_gain=base_gain,
        )
        # Track loser pair activity passively so win-trading between the same two users is caught
        _FARM_TRACKER.record_pair_activity(
            user_id=loser.id,
            opponent_id=winner.id,
            proposed_gain=0,
        )

        w_stat.elo = max(MIN_ELO, min(MAX_ELO, w_stat.elo + final_gain))
        w_stat.wins += 1

        l_stat.elo = max(MIN_ELO, min(MAX_ELO, l_stat.elo + base_loss))
        l_stat.losses += 1

        stats_map[winner.id] = w_stat
        stats_map[loser.id] = l_stat

        if channel is not None and stats_map:
            rendered = _render_leaderboard_text(stats_map)
            try:
                if target_msg is not None:
                    await target_msg.edit(content=rendered)
                else:
                    await channel.send(content=rendered)
            except discord.HTTPException:
                pass

        gain_str = f"+{final_gain}" if final_gain >= 0 else str(final_gain)
        w_rank = _elo_to_rank(w_stat.elo)
        l_rank = _elo_to_rank(l_stat.elo)
        extra = f"\n{farm_note}" if farm_note else ""
        return (
            f"\n📈 **Competitive Elo ({difficulty_mult:.2f}x):** "
            f"{winner.mention} `{gain_str}` → **{w_stat.elo:,}** ({_rank_badge(w_rank)} {w_rank}) • "
            f"{loser.mention} `{base_loss}` → **{l_stat.elo:,}** ({_rank_badge(l_rank)} {l_rank}){extra}"
        )


# ---------------------------------------------------------------------------
# Game Rule Modifiers & Presets
# ---------------------------------------------------------------------------

@dataclass
class GameRules:
    game_key: str
    modified: bool = False
    preset_index: int = 0
    # Connect 4
    c4_rows: int = 6
    c4_cols: int = 7
    c4_target: int = 4
    c4_theme: str = "classic"
    # Tic-Tac-Toe
    ttt_size: int = 3
    ttt_target: int = 3
    ttt_theme: str = "classic"
    # Blackjack
    bj_target: int = 21
    bj_dealer_stand: int = 17
    bj_decks: int = 6
    # Number Guess
    ng_max: int = 100
    ng_attempts: int = 7
    # Slots
    slots_reels: int = 3
    slots_mode: Literal["any", "line"] = "any"
    # Poker
    poker_max_discards: int = 3
    poker_wild_deuces: bool = False
    # Coinflip
    cf_best_of: int = 1

    def cycle_preset(self) -> str:
        g = self.game_key
        if g == "connect4":
            presets = [
                ("Standard (6×7 • Connect 4)", False, 6, 7, 4),
                ("Large Board (9×10 • Connect 6)", True, 9, 10, 6),
                ("MEGA Board (11×14 • Connect 8)", True, 11, 14, 8),
                ("Blitz (5×6 • Connect 3)", True, 5, 6, 3),
            ]
            self.preset_index = (self.preset_index + 1) % len(presets)
            label, mod, r, c, t = presets[self.preset_index]
            self.modified, self.c4_rows, self.c4_cols, self.c4_target = mod, r, c, t
            return label

        if g == "tictactoe":
            presets = [
                ("Classic (3×3 • 3 in a row)", False, 3, 3),
                ("Extended (4×4 • 4 in a row)", True, 4, 4),
                ("Gomoku Arena (5×5 • 4 in a row)", True, 5, 4),
                ("Grand Grid (5×5 • 5 in a row)", True, 5, 5),
            ]
            self.preset_index = (self.preset_index + 1) % len(presets)
            label, mod, sz, tgt = presets[self.preset_index]
            self.modified, self.ttt_size, self.ttt_target = mod, sz, tgt
            return label

        if g == "blackjack":
            presets = [
                ("Vegas Standard (21 • Stand 17 • 6 Decks)", False, 21, 17, 6),
                ("Single-Deck Pro (21 • Stand 17 • 1 Deck)", True, 21, 17, 1),
                ("High Limit 25 (25 • Stand 20 • 4 Decks)", True, 25, 20, 4),
                ("Extreme 31 (31 • Stand 25 • 2 Decks)", True, 31, 25, 2),
            ]
            self.preset_index = (self.preset_index + 1) % len(presets)
            label, mod, tgt, st, dk = presets[self.preset_index]
            self.modified, self.bj_target, self.bj_dealer_stand, self.bj_decks = mod, tgt, st, dk
            return label

        if g == "numberguess":
            presets = [
                ("Standard (1–100 • 7 Guesses)", False, 100, 7),
                ("Hardcore (1–500 • 8 Guesses)", True, 500, 8),
                ("Nightmare (1–2,500 • 10 Guesses)", True, 2500, 10),
                ("Impossible (1–10,000 • 12 Guesses)", True, 10000, 12),
            ]
            self.preset_index = (self.preset_index + 1) % len(presets)
            label, mod, mx, att = presets[self.preset_index]
            self.modified, self.ng_max, self.ng_attempts = mod, mx, att
            return label

        if g == "slots":
            presets = [
                ("Classic 3-Reel (2+ Match)", False, 3, "any"),
                ("Pro 3-Reel (Full Line Only)", True, 3, "line"),
                ("High Roller 4-Reel (Full Line)", True, 4, "line"),
                ("Mega Jackpot 5-Reel (Full Line)", True, 5, "line"),
            ]
            self.preset_index = (self.preset_index + 1) % len(presets)
            label, mod, reels, mode = presets[self.preset_index]
            self.modified, self.slots_reels, self.slots_mode = mod, reels, mode  # type: ignore[assignment]
            return label

        if g == "poker":
            presets = [
                ("Classic 5-Card Draw (3 Discards)", False, 3, False),
                ("Deuces Wild (3 Discards • 2s Wild)", True, 3, True),
                ("Tight Draw (1 Discard • Standard)", True, 1, False),
                ("Cold Deal (0 Discards • Pure Luck)", True, 0, False),
            ]
            self.preset_index = (self.preset_index + 1) % len(presets)
            label, mod, disc, wild = presets[self.preset_index]
            self.modified, self.poker_max_discards, self.poker_wild_deuces = mod, disc, wild
            return label

        if g == "coinflip":
            presets = [
                ("Sudden Death (Best of 1)", False, 1),
                ("Competitive (Best of 3)", True, 3),
                ("Championship (Best of 5)", True, 5),
                ("Marathon (Best of 7)", True, 7),
            ]
            self.preset_index = (self.preset_index + 1) % len(presets)
            label, mod, bo = presets[self.preset_index]
            self.modified, self.cf_best_of = mod, bo
            return label

        return "Default"

    def difficulty_multiplier(self) -> float:
        g = self.game_key
        if g == "connect4":
            area_factor = (self.c4_rows * self.c4_cols) / 42.0
            target_factor = self.c4_target / 4.0
            raw = 0.45 * area_factor + 0.55 * target_factor
            return round(max(0.9, min(2.8, 1.0 + (raw - 1.0) * 1.35 if raw > 1.0 else raw)), 2)
        if g == "tictactoe":
            size_factor = (self.ttt_size * self.ttt_size) / 9.0
            target_factor = self.ttt_target / 3.0
            raw = 0.4 * size_factor + 0.6 * target_factor
            return round(max(0.95, min(2.5, 1.0 + (raw - 1.0) * 1.35 if raw > 1.0 else raw)), 2)
        if g == "blackjack":
            deck_bonus = 1.3 if self.bj_decks == 1 else (0.95 if self.bj_decks >= 8 else 1.0)
            target_bonus = 1.0 + max(0, self.bj_target - 21) * 0.065
            return round(max(0.95, min(2.4, deck_bonus * target_bonus)), 2)
        if g == "numberguess":
            optimal_tries = max(1.0, math.log2(max(2, self.ng_max)))
            raw = optimal_tries / max(1, self.ng_attempts)
            return round(max(0.9, min(2.8, 1.0 + (raw - 1.0) * 1.4 if raw > 1.0 else raw)), 2)
        if g == "slots":
            reel_bonus = 1.0 + (self.slots_reels - 3) * 0.42
            mode_bonus = 1.55 if self.slots_mode == "line" else 1.0
            return round(max(0.95, min(2.75, reel_bonus * mode_bonus)), 2)
        if g == "poker":
            discard_factor = 1.35 if self.poker_max_discards <= 1 else (0.95 if self.poker_max_discards >= 5 else 1.0)
            wild_factor = 1.25 if self.poker_wild_deuces else 1.0
            return round(max(0.95, min(2.2, discard_factor * wild_factor)), 2)
        if g == "coinflip":
            return round(1.0 + (self.cf_best_of - 1) * 0.18, 2)
        return 1.0

    def difficulty_bar(self) -> str:
        mult = self.difficulty_multiplier()
        filled = max(1, min(5, round((mult - 0.75) / 0.38)))
        return "🟥" * filled + "⬛" * (5 - filled) + f" **`{mult:.2f}x`**"

    def summary_text(self) -> str:
        tag = "Modified" if self.modified else "Default"
        g = self.game_key
        if g == "connect4":
            d1, d2, _ = CONNECT_THEMES.get(self.c4_theme, CONNECT_THEMES["classic"])
            return f"**{tag}** • `{self.c4_rows}×{self.c4_cols}` • Connect **{self.c4_target}** • {d1} vs {d2}"
        if g == "tictactoe":
            m1, m2, _ = TTT_THEMES.get(self.ttt_theme, TTT_THEMES["classic"])
            return f"**{tag}** • `{self.ttt_size}×{self.ttt_size}` • **{self.ttt_target}** in a row • `{m1}` vs `{m2}`"
        if g == "blackjack":
            return f"**{tag}** • Target `{self.bj_target}` • Dealer `{self.bj_dealer_stand}` • `{self.bj_decks}` deck(s)"
        if g == "numberguess":
            return f"**{tag}** • `1–{self.ng_max:,}` • `{self.ng_attempts}` guesses"
        if g == "slots":
            mode_label = "Full Line" if self.slots_mode == "line" else "2+ Match"
            return f"**{tag}** • `{self.slots_reels}` reels • `{mode_label}`"
        if g == "poker":
            wild = "Deuces Wild" if self.poker_wild_deuces else "Standard"
            return f"**{tag}** • Max `{self.poker_max_discards}` discards • `{wild}`"
        if g == "coinflip":
            return f"**{tag}** • Best of `{self.cf_best_of}`"
        return f"**{tag}**"


class RuleModifierModal(discord.ui.Modal):
    def __init__(self, lobby: "MinigameLobbyView", game_key: str):
        super().__init__(title=f"Customize {_game_title(game_key)}")
        self.lobby = lobby
        self.game_key = game_key
        r = lobby.rules

        if game_key == "connect4":
            self.f1 = discord.ui.TextInput(label="Rows (4–12)", default=str(r.c4_rows), max_length=2)
            self.f2 = discord.ui.TextInput(label="Columns (4–14)", default=str(r.c4_cols), max_length=2)
            self.f3 = discord.ui.TextInput(label="In-a-Row to Win (3–10)", default=str(r.c4_target), max_length=2)
            self.f4 = discord.ui.TextInput(label="Theme: classic, neon, toxic, crimson", default=r.c4_theme, max_length=12)
            for item in (self.f1, self.f2, self.f3, self.f4):
                self.add_item(item)
        elif game_key == "tictactoe":
            self.f1 = discord.ui.TextInput(label="Grid Size (3 to 5)", default=str(r.ttt_size), max_length=1)
            self.f2 = discord.ui.TextInput(label="In-a-Row Needed (3–5)", default=str(r.ttt_target), max_length=1)
            self.f3 = discord.ui.TextInput(label="Theme: classic, duel, elements", default=r.ttt_theme, max_length=12)
            for item in (self.f1, self.f2, self.f3):
                self.add_item(item)
        elif game_key == "blackjack":
            self.f1 = discord.ui.TextInput(label="Target Score (15–31)", default=str(r.bj_target), max_length=2)
            self.f2 = discord.ui.TextInput(label="Dealer Stands On (12–25)", default=str(r.bj_dealer_stand), max_length=2)
            self.f3 = discord.ui.TextInput(label="Number of Decks (1–8)", default=str(r.bj_decks), max_length=1)
            for item in (self.f1, self.f2, self.f3):
                self.add_item(item)
        elif game_key == "numberguess":
            self.f1 = discord.ui.TextInput(label="Max Number (10–10000)", default=str(r.ng_max), max_length=5)
            self.f2 = discord.ui.TextInput(label="Max Guesses (3–20)", default=str(r.ng_attempts), max_length=2)
            for item in (self.f1, self.f2):
                self.add_item(item)
        elif game_key == "slots":
            self.f1 = discord.ui.TextInput(label="Reels (3–5)", default=str(r.slots_reels), max_length=1)
            self.f2 = discord.ui.TextInput(label="Mode: 'any' or 'line'", default=r.slots_mode, max_length=10)
            for item in (self.f1, self.f2):
                self.add_item(item)
        elif game_key == "poker":
            self.f1 = discord.ui.TextInput(label="Max Discards (0–5)", default=str(r.poker_max_discards), max_length=1)
            self.f2 = discord.ui.TextInput(label="Wild Deuces? ('yes' or 'no')", default="yes" if r.poker_wild_deuces else "no", max_length=5)
            for item in (self.f1, self.f2):
                self.add_item(item)
        elif game_key == "coinflip":
            self.f1 = discord.ui.TextInput(label="Best-of (1, 3, 5, 7, or 9)", default=str(r.cf_best_of), max_length=1)
            self.add_item(self.f1)

    async def on_submit(self, interaction: discord.Interaction):
        if interaction.user.id != self.lobby.p1.id:
            await _safe_send_ephemeral(interaction, "Only Player 1 can modify rules.")
            return

        r = GameRules(game_key=self.game_key, modified=True)
        try:
            if self.game_key == "connect4":
                rows, cols, target = int(self.f1.value.strip()), int(self.f2.value.strip()), int(self.f3.value.strip())
                theme = self.f4.value.strip().lower()
                if not (4 <= rows <= 12 and 4 <= cols <= 14):
                    raise ValueError("Rows must be `4–12` and Columns `4–14`.")
                max_t = min(10, max(rows, cols))
                if not (3 <= target <= max_t):
                    raise ValueError(f"Target must be `3–{max_t}`.")
                if theme not in CONNECT_THEMES:
                    raise ValueError(f"Theme must be one of: `{', '.join(CONNECT_THEMES)}`.")
                r.c4_rows, r.c4_cols, r.c4_target, r.c4_theme = rows, cols, target, theme
            elif self.game_key == "tictactoe":
                size, target = int(self.f1.value.strip()), int(self.f2.value.strip())
                theme = self.f3.value.strip().lower()
                if not (3 <= size <= 5):
                    raise ValueError("Grid size must be `3`, `4`, or `5`.")
                if not (3 <= target <= size):
                    raise ValueError(f"Target must be `3–{size}`.")
                if theme not in TTT_THEMES:
                    raise ValueError(f"Theme must be one of: `{', '.join(TTT_THEMES)}`.")
                r.ttt_size, r.ttt_target, r.ttt_theme = size, target, theme
            elif self.game_key == "blackjack":
                target, stand, decks = int(self.f1.value.strip()), int(self.f2.value.strip()), int(self.f3.value.strip())
                if not (15 <= target <= 31):
                    raise ValueError("Target must be `15–31`.")
                if not (12 <= stand <= target - 1):
                    raise ValueError(f"Dealer stand must be `12–{target - 1}`.")
                if not (1 <= decks <= 8):
                    raise ValueError("Decks must be `1–8`.")
                r.bj_target, r.bj_dealer_stand, r.bj_decks = target, stand, decks
            elif self.game_key == "numberguess":
                ng_max, attempts = int(self.f1.value.strip()), int(self.f2.value.strip())
                if not (10 <= ng_max <= 10000):
                    raise ValueError("Max number must be `10–10000`.")
                if not (3 <= attempts <= 20):
                    raise ValueError("Attempts must be `3–20`.")
                r.ng_max, r.ng_attempts = ng_max, attempts
            elif self.game_key == "slots":
                reels = int(self.f1.value.strip())
                mode = self.f2.value.strip().lower()
                if not (3 <= reels <= 5):
                    raise ValueError("Reels must be `3–5`.")
                if mode not in {"any", "line"}:
                    raise ValueError("Mode must be `any` or `line`.")
                r.slots_reels, r.slots_mode = reels, mode  # type: ignore[assignment]
            elif self.game_key == "poker":
                disc = int(self.f1.value.strip())
                wild_raw = self.f2.value.strip().lower()
                if not (0 <= disc <= 5):
                    raise ValueError("Max discards must be `0–5`.")
                if wild_raw not in {"yes", "no", "true", "false", "on", "off"}:
                    raise ValueError("Wild deuces must be `yes` or `no`.")
                r.poker_max_discards = disc
                r.poker_wild_deuces = wild_raw in {"yes", "true", "on"}
            elif self.game_key == "coinflip":
                bo = int(self.f1.value.strip())
                if bo not in {1, 3, 5, 7, 9}:
                    raise ValueError("Best-of must be `1`, `3`, `5`, `7`, or `9`.")
                r.cf_best_of = bo
        except ValueError as exc:
            await _safe_send_ephemeral(interaction, f"Invalid setting: {exc}")
            return

        self.lobby.rules = r
        self.lobby._rebuild_ui()
        await interaction.response.edit_message(embed=self.lobby.build_embed(), view=self.lobby)


# ---------------------------------------------------------------------------
# Base Minigame View (10-Min Inactivity Win for Non-Active Side)
# ---------------------------------------------------------------------------

class BaseMinigameView(discord.ui.View):
    def __init__(
        self,
        bot: commands.Bot | None,
        p1: discord.abc.User,
        p2: discord.abc.User | None,
        rules: GameRules,
    ):
        super().__init__(timeout=INACTIVITY_TIMEOUT_SECONDS)
        self.bot = bot
        self.p1 = p1
        self.p2 = p2
        self.rules = rules
        self.message: discord.Message | None = None
        self.finished = False
        self._inactivity_task: asyncio.Task | None = None
        self._reset_inactivity_timer()

    def _current_active_user_id(self) -> int | None:
        return self.p1.id

    def _reset_inactivity_timer(self) -> None:
        if self._inactivity_task and not self._inactivity_task.done():
            self._inactivity_task.cancel()
        if not self.finished:
            self._inactivity_task = asyncio.create_task(self._watch_inactivity())

    def _stop_inactivity_timer(self) -> None:
        if self._inactivity_task and not self._inactivity_task.done():
            self._inactivity_task.cancel()

    async def _watch_inactivity(self) -> None:
        try:
            await asyncio.sleep(INACTIVITY_TIMEOUT_SECONDS)
        except asyncio.CancelledError:
            return

        if self.finished:
            return
        self.finished = True
        self.stop()

        active_uid = self._current_active_user_id()
        if self.p2 is not None:
            if active_uid == self.p1.id:
                winner, loser = self.p2, self.p1
            else:
                winner, loser = self.p1, self.p2
            elo_note = await record_competitive_outcome(
                self.bot,
                p1=self.p1,
                p2=self.p2,
                winner=winner,
                loser=loser,
                difficulty_mult=self.rules.difficulty_multiplier(),
            )
            msg_text = (
                f"⏱️ **10-Minute Inactivity Win!** {loser.mention} took too long on their turn.\n"
                f"🏆 **{winner.mention}** wins by inactivity!{elo_note}"
            )
        else:
            msg_text = (
                f"⏱️ **Match Timed Out (10m Inactivity).** {self.p1.mention} did not act in time."
                f"\n🎮 *Solo match — 0 Elo changed.*"
            )

        for child in self.children:
            if isinstance(child, (discord.ui.Button, discord.ui.Select)):
                child.disabled = True

        if self.message is not None:
            try:
                await self.message.edit(
                    embed=make_embed("⏱️ Match Ended — Inactivity", msg_text, XM_WARNING),
                    view=self,
                )
            except discord.HTTPException:
                pass

    def _disable_game_buttons(self) -> None:
        for child in self.children:
            if isinstance(child, discord.ui.Button) and child.custom_id not in {"mg_rematch", "mg_menu"}:
                child.disabled = True

    def _attach_postgame_controls(self, row: int = 1) -> None:
        self._stop_inactivity_timer()
        self._disable_game_buttons()
        rematch = discord.ui.Button(
            label="Play Again",
            emoji="🔁",
            style=discord.ButtonStyle.success,
            custom_id="mg_rematch",
            row=row,
        )
        rematch.callback = self._on_rematch
        self.add_item(rematch)

        back = discord.ui.Button(
            label="Game Menu",
            emoji="🎮",
            style=discord.ButtonStyle.secondary,
            custom_id="mg_menu",
            row=row,
        )
        back.callback = self._on_menu
        self.add_item(back)

    async def _on_rematch(self, interaction: discord.Interaction) -> None:
        allowed = {self.p1.id} | ({self.p2.id} if self.p2 else set())
        if interaction.user.id not in allowed:
            await _safe_send_ephemeral(interaction, "Only players from this match can start a rematch.")
            return
        self._stop_inactivity_timer()
        self.stop()
        await _launch_game_on_message(interaction, self.bot, self.p1, self.p2, self.rules)

    async def _on_menu(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self.p1.id:
            await _safe_send_ephemeral(interaction, f"Only Player 1 ({self.p1.mention}) can return to the menu.")
            return
        self._stop_inactivity_timer()
        self.stop()
        _, _, stats_map = await _load_channel_leaderboard(self.bot)
        lobby = MinigameLobbyView(bot=self.bot, p1=self.p1, p2=self.p2, stats_cache=stats_map)
        await interaction.response.edit_message(embed=lobby.build_embed(), view=lobby)
        lobby.message = interaction.message

    async def on_timeout(self) -> None:
        if not self.finished:
            await self._watch_inactivity()


# ---------------------------------------------------------------------------
# 1. Connect 4
# ---------------------------------------------------------------------------

class ConnectColumnButton(discord.ui.Button["ConnectGameView"]):
    def __init__(self, col: int):
        super().__init__(label=str(col + 1), style=discord.ButtonStyle.secondary, row=col // 5)
        self.col = col

    async def callback(self, interaction: discord.Interaction):
        view = self.view
        assert view is not None
        if view.finished:
            await _safe_send_ephemeral(interaction, "This match has already ended.")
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
            await _safe_send_ephemeral(interaction, f"Column {self.col + 1} is full.")
            return

        view.last_drop = (landed_row, self.col)
        if view.grid[0][self.col] is not None:
            self.disabled = True

        ctrl_row = (view.cols - 1) // 5 + 1

        if view.check_connect(landed_row, self.col, view.current_disc):
            view.finished = True
            winner = view.current_player
            loser = view.p2 if winner.id == view.p1.id else view.p1
            elo_note = await record_competitive_outcome(
                view.bot,
                p1=view.p1,
                p2=view.p2,
                winner=winner,
                loser=loser,
                difficulty_mult=view.rules.difficulty_multiplier(),
            )
            view._attach_postgame_controls(row=ctrl_row)
            await interaction.response.edit_message(
                embed=make_embed(
                    f"{view.disc1} Connect {view.target} — Victory!",
                    f"🏆 **{winner.mention}** ({view.current_disc}) connected **{view.target}** in a row!{elo_note}\n\n{view.render_grid()}",
                    XM_SUCCESS,
                ),
                view=view,
            )
            return

        if all(view.grid[0][c] is not None for c in range(view.cols)):
            view.finished = True
            view._attach_postgame_controls(row=ctrl_row)
            await interaction.response.edit_message(
                embed=make_embed(
                    f"{view.disc1} Connect {view.target} — Draw",
                    f"🤝 Board is full! No Elo changed.\n\n{view.render_grid()}",
                    XM_WARNING,
                ),
                view=view,
            )
            return

        view.p1_turn = not view.p1_turn
        view._reset_inactivity_timer()
        await interaction.response.edit_message(embed=view.build_embed(), view=view)


class ConnectGameView(BaseMinigameView):
    def __init__(self, bot: commands.Bot | None, p1: discord.abc.User, p2: discord.abc.User, rules: GameRules):
        self.p2: discord.abc.User = p2
        self.rows = rules.c4_rows
        self.cols = rules.c4_cols
        self.target = rules.c4_target
        self.disc1, self.disc2, _ = CONNECT_THEMES.get(rules.c4_theme, CONNECT_THEMES["classic"])
        self.grid: list[list[str | None]] = [[None for _ in range(self.cols)] for _ in range(self.rows)]
        self.p1_turn = True
        self.last_drop: tuple[int, int] | None = None
        super().__init__(bot, p1, p2, rules)

        for c in range(self.cols):
            self.add_item(ConnectColumnButton(c))

        forfeit_btn = discord.ui.Button(
            label="Forfeit",
            emoji="🏳️",
            style=discord.ButtonStyle.danger,
            row=(self.cols - 1) // 5 + 1,
        )
        forfeit_btn.callback = self._on_forfeit
        self.add_item(forfeit_btn)

    def _current_active_user_id(self) -> int | None:
        return self.p1.id if self.p1_turn else self.p2.id

    async def _on_forfeit(self, interaction: discord.Interaction):
        if self.finished:
            await _safe_send_ephemeral(interaction, "This match is already over.")
            return
        if interaction.user.id not in {self.p1.id, self.p2.id}:
            await _safe_send_ephemeral(interaction, "Only players in this match can forfeit.")
            return
        self.finished = True
        loser = interaction.user
        winner = self.p2 if loser.id == self.p1.id else self.p1
        elo_note = await record_competitive_outcome(
            self.bot,
            p1=self.p1,
            p2=self.p2,
            winner=winner,
            loser=loser,
            difficulty_mult=self.rules.difficulty_multiplier(),
        )
        self._attach_postgame_controls(row=(self.cols - 1) // 5 + 1)
        await interaction.response.edit_message(
            embed=make_embed(
                f"{self.disc1} Connect {self.target} — Forfeit",
                f"🏳️ {loser.mention} forfeited. 🏆 **{winner.mention}** wins!{elo_note}\n\n{self.render_grid()}",
                XM_WARNING,
            ),
            view=self,
        )

    @property
    def current_player(self) -> discord.abc.User:
        return self.p1 if self.p1_turn else self.p2

    @property
    def current_disc(self) -> str:
        return self.disc1 if self.p1_turn else self.disc2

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
            cells = []
            for c_idx, cell in enumerate(row):
                if cell is None:
                    cells.append("⚫")
                elif self.last_drop == (r_idx, c_idx):
                    cells.append("💢" if cell == self.disc1 else "⭐")
                else:
                    cells.append(cell)
            lines.append("".join(cells))
        if self.cols <= 10:
            lines.append("".join(COL_ICONS[: self.cols]))
        else:
            lines.append("".join(COL_ICONS[:10]) + "`11 12 13 14`")
        return "\n".join(lines)

    def build_embed(self) -> discord.Embed:
        return make_embed(
            f"{self.disc1} Connect {self.target} ({self.rows}×{self.cols})",
            f"**P1 ({self.disc1}):** {self.p1.mention} • **P2 ({self.disc2}):** {self.p2.mention}\n"
            f"**Rules:** {self.rules.summary_text()} • **Multiplier:** `{self.rules.difficulty_multiplier():.2f}x`\n"
            f"**Turn:** {self.current_player.mention} ({self.current_disc}) • *10m inactivity limit*\n\n"
            f"{self.render_grid()}",
            XM_PRIMARY,
        )


# ---------------------------------------------------------------------------
# 2. Tic-Tac-Toe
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
            await _safe_send_ephemeral(interaction, "That square is already taken.")
            return

        mark = view.mark1 if view.p1_turn else view.mark2
        view.board[self.r][self.c] = mark
        self.label = mark
        self.disabled = True
        self.style = discord.ButtonStyle.danger if view.p1_turn else discord.ButtonStyle.primary

        ctrl_row = 4 if view.size == 5 else view.size

        if view.check_winner(self.r, self.c, mark):
            view.finished = True
            winner = view.p1 if view.p1_turn else view.p2
            loser = view.p2 if view.p1_turn else view.p1
            elo_note = await record_competitive_outcome(
                view.bot,
                p1=view.p1,
                p2=view.p2,
                winner=winner,
                loser=loser,
                difficulty_mult=view.rules.difficulty_multiplier(),
            )
            if view.size == 5:
                for item in list(view.children):
                    if isinstance(item, discord.ui.Button) and item.row == 4:
                        view.remove_item(item)
            view._attach_postgame_controls(row=ctrl_row)

            await interaction.response.edit_message(
                embed=make_embed(
                    "⭕ Tic-Tac-Toe — Winner!",
                    f"🏆 **{winner.mention} (`{mark}`)** connected **{view.target}** in a row!{elo_note}",
                    XM_SUCCESS,
                ),
                view=view,
            )
            return

        if all(cell is not None for row in view.board for cell in row):
            view.finished = True
            if view.size == 5:
                for item in list(view.children):
                    if isinstance(item, discord.ui.Button) and item.row == 4:
                        view.remove_item(item)
            view._attach_postgame_controls(row=ctrl_row)
            await interaction.response.edit_message(
                embed=make_embed("⭕ Tic-Tac-Toe — Draw", "🤝 Board full with no winner. No Elo changed.", XM_WARNING),
                view=view,
            )
            return

        view.p1_turn = not view.p1_turn
        view._reset_inactivity_timer()
        await interaction.response.edit_message(embed=view.build_embed(), view=view)


class TicTacToeView(BaseMinigameView):
    def __init__(self, bot: commands.Bot | None, p1: discord.abc.User, p2: discord.abc.User, rules: GameRules):
        self.p2: discord.abc.User = p2
        self.size = rules.ttt_size
        self.target = rules.ttt_target
        self.mark1, self.mark2, _ = TTT_THEMES.get(rules.ttt_theme, TTT_THEMES["classic"])
        self.board: list[list[str | None]] = [[None for _ in range(self.size)] for _ in range(self.size)]
        self.p1_turn = True
        super().__init__(bot, p1, p2, rules)

        for r in range(self.size):
            for c in range(self.size):
                self.add_item(TTTCellButton(r, c))

    def _current_active_user_id(self) -> int | None:
        return self.p1.id if self.p1_turn else self.p2.id

    @property
    def current_player(self) -> discord.abc.User:
        return self.p1 if self.p1_turn else self.p2

    def check_winner(self, r: int, c: int, mark: str) -> bool:
        for dr, dc in ((0, 1), (1, 0), (1, 1), (1, -1)):
            count = 1
            for sign in (1, -1):
                nr, nc = r + sign * dr, c + sign * dc
                while 0 <= nr < self.size and 0 <= nc < self.size and self.board[nr][nc] == mark:
                    count += 1
                    nr += sign * dr
                    nc += sign * dc
            if count >= self.target:
                return True
        return False

    def build_embed(self) -> discord.Embed:
        mark = self.mark1 if self.p1_turn else self.mark2
        return make_embed(
            f"⭕ Tic-Tac-Toe ({self.size}×{self.size})",
            f"**P1 (`{self.mark1}`):** {self.p1.mention} • **P2 (`{self.mark2}`):** {self.p2.mention}\n"
            f"**Rules:** {self.rules.summary_text()}\n"
            f"**Turn:** {self.current_player.mention} (`{mark}`) • *10m inactivity limit*",
            XM_PRIMARY,
        )


# ---------------------------------------------------------------------------
# 3. Blackjack
# ---------------------------------------------------------------------------

def _new_shoe(decks: int = 6) -> list[str]:
    shoe = [f"{r}{s}" for _ in range(decks) for s in SUITS for r in RANKS]
    random.shuffle(shoe)
    return shoe


def _score_hand(hand: list[str], target_limit: int = 21) -> tuple[int, bool]:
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
    while total > target_limit and aces > 0:
        total -= 10
        aces -= 1
    return total, (aces > 0 and total <= target_limit)


class BlackjackView(BaseMinigameView):
    def __init__(self, bot: commands.Bot | None, p1: discord.abc.User, p2: discord.abc.User | None, rules: GameRules):
        self.target = rules.bj_target
        self.dealer_stand = rules.bj_dealer_stand
        self.shoe = _new_shoe(rules.bj_decks)

        self.p1_hand = [self._draw(), self._draw()]
        self.p1_done = False
        self.p1_doubled = False

        self.p2_hand = [self._draw(), self._draw()] if p2 else []
        self.p2_done = False if p2 else True
        self.p2_doubled = False

        self.dealer_hand = [self._draw(), self._draw()] if not p2 else []
        self.turn_user_id: int | None = p1.id
        self.summary = ""
        self.winner_user: discord.abc.User | None = None
        self.loser_user: discord.abc.User | None = None
        super().__init__(bot, p1, p2, rules)

        if _score_hand(self.p1_hand, self.target)[0] >= self.target:
            self._finish_player_turn("p1")
        self._sync_button_states()

    def _current_active_user_id(self) -> int | None:
        return self.turn_user_id

    def _draw(self) -> str:
        if not self.shoe:
            self.shoe = _new_shoe(self.rules.bj_decks)
        return self.shoe.pop()

    def _fmt(self, hand: list[str], hide_hole: bool = False, doubled: bool = False) -> str:
        if hide_hole and len(hand) >= 2:
            return f"`{hand[0]}` `[??]`"
        total, soft = _score_hand(hand, self.target)
        suffix = f" ({total}{' soft' if soft else ''})"
        if total > self.target:
            suffix += " **BUST**"
        elif len(hand) == 2 and total == self.target:
            suffix += f" **NATURAL {self.target}**"
        if doubled:
            suffix += " [2x]"
        return " ".join(f"`{c}`" for c in hand) + suffix

    def _resolve_match(self) -> None:
        if self.p2 is None:
            while _score_hand(self.dealer_hand, self.target)[0] < self.dealer_stand:
                self.dealer_hand.append(self._draw())
            t1, _ = _score_hand(self.p1_hand, self.target)
            td, _ = _score_hand(self.dealer_hand, self.target)
            if t1 > self.target:
                self.summary = f"💥 {self.p1.mention} busted (`{t1}` > `{self.target}`). Dealer has `{td}`."
            elif td > self.target or t1 > td:
                self.summary = f"🏆 **{self.p1.mention} beats Dealer!** (`{t1}` vs `{td}`)"
            elif td > t1:
                self.summary = f"Dealer wins (`{td}` vs `{t1}`)."
            else:
                self.summary = f"🤝 **Push (Tie)** at `{t1}`."
        else:
            t1, _ = _score_hand(self.p1_hand, self.target)
            t2, _ = _score_hand(self.p2_hand, self.target)
            if t1 > self.target and t2 > self.target:
                self.summary = f"💥 Both busted (`{t1}` & `{t2}`). Draw!"
            elif t1 > self.target:
                self.summary = f"🏆 **{self.p2.mention} wins!** {self.p1.mention} busted (`{t1}` vs `{t2}`)."
                self.winner_user, self.loser_user = self.p2, self.p1
            elif t2 > self.target:
                self.summary = f"🏆 **{self.p1.mention} wins!** {self.p2.mention} busted (`{t2}` vs `{t1}`)."
                self.winner_user, self.loser_user = self.p1, self.p2
            elif t1 > t2:
                self.summary = f"🏆 **{self.p1.mention} wins!** (`{t1}` vs `{t2}`)"
                self.winner_user, self.loser_user = self.p1, self.p2
            elif t2 > t1:
                self.summary = f"🏆 **{self.p2.mention} wins!** (`{t2}` vs `{t1}`)"
                self.winner_user, self.loser_user = self.p2, self.p1
            else:
                self.summary = f"🤝 **Tie game!** Both at `{t1}`."

        self.turn_user_id = None
        self.finished = True
        self._attach_postgame_controls(row=1)

    async def _finalize_and_edit(self, interaction: discord.Interaction) -> None:
        elo_note = ""
        if self.finished:
            elo_note = await record_competitive_outcome(
                self.bot,
                p1=self.p1,
                p2=self.p2,
                winner=self.winner_user,
                loser=self.loser_user,
                difficulty_mult=self.rules.difficulty_multiplier(),
            )
        else:
            self._reset_inactivity_timer()
        await interaction.response.edit_message(embed=self.build_embed(extra_note=elo_note), view=self)

    def _finish_player_turn(self, which: Literal["p1", "p2"]) -> None:
        if which == "p1":
            self.p1_done = True
            if self.p2 is not None:
                if _score_hand(self.p2_hand, self.target)[0] >= self.target:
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
            return _score_hand(self.p1_hand, self.target)[0] in {9, 10, 11}
        if self.p2 and self.turn_user_id == self.p2.id and len(self.p2_hand) == 2 and not self.p2_doubled:
            return _score_hand(self.p2_hand, self.target)[0] in {9, 10, 11}
        return False

    def _sync_button_states(self) -> None:
        can_dbl = self._can_double_current()
        for child in self.children:
            if isinstance(child, discord.ui.Button) and child.custom_id not in {"mg_rematch", "mg_menu"}:
                if self.finished:
                    child.disabled = True
                elif child.custom_id == "bj_double":
                    child.disabled = not can_dbl
                else:
                    child.disabled = False

    def build_embed(self, extra_note: str = "") -> discord.Embed:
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

        if self.finished:
            return make_embed(
                f"🃏 Blackjack (Target {self.target}) — Final",
                f"**Rules:** {self.rules.summary_text()}\n\n{body}\n\n{self.summary}{extra_note}",
                XM_SUCCESS,
            )
        return make_embed(
            f"🃏 Blackjack (Target {self.target})",
            f"**Rules:** {self.rules.summary_text()}\n\n{body}\n\n**Turn:** <@{self.turn_user_id}> • *10m inactivity limit*",
            XM_PRIMARY,
        )

    @discord.ui.button(label="Hit", style=discord.ButtonStyle.success, custom_id="bj_hit", row=0)
    async def hit_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        if self.finished or self.turn_user_id is None:
            await _safe_send_ephemeral(interaction, "This hand is over.")
            return
        if interaction.user.id != self.turn_user_id:
            await _safe_send_ephemeral(interaction, f"Wait for <@{self.turn_user_id}>'s turn.")
            return

        if self.turn_user_id == self.p1.id:
            self.p1_hand.append(self._draw())
            if _score_hand(self.p1_hand, self.target)[0] >= self.target:
                self._finish_player_turn("p1")
        else:
            self.p2_hand.append(self._draw())
            if _score_hand(self.p2_hand, self.target)[0] >= self.target:
                self._finish_player_turn("p2")

        self._sync_button_states()
        await self._finalize_and_edit(interaction)

    @discord.ui.button(label="Stand", style=discord.ButtonStyle.secondary, custom_id="bj_stand", row=0)
    async def stand_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        if self.finished or self.turn_user_id is None:
            await _safe_send_ephemeral(interaction, "This hand is over.")
            return
        if interaction.user.id != self.turn_user_id:
            await _safe_send_ephemeral(interaction, f"Wait for <@{self.turn_user_id}>'s turn.")
            return

        self._finish_player_turn("p1" if self.turn_user_id == self.p1.id else "p2")
        self._sync_button_states()
        await self._finalize_and_edit(interaction)

    @discord.ui.button(label="Double Down", style=discord.ButtonStyle.primary, custom_id="bj_double", row=0)
    async def double_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        if self.finished or self.turn_user_id is None:
            await _safe_send_ephemeral(interaction, "This hand is over.")
            return
        if interaction.user.id != self.turn_user_id:
            await _safe_send_ephemeral(interaction, f"Wait for <@{self.turn_user_id}>'s turn.")
            return
        if not self._can_double_current():
            await _safe_send_ephemeral(interaction, "Double Down is available on 9–11 with 2 cards.")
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
        await self._finalize_and_edit(interaction)

    @discord.ui.button(label="Surrender", emoji="🏳️", style=discord.ButtonStyle.danger, custom_id="bj_surrender", row=0)
    async def surrender_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        if self.finished or self.turn_user_id is None:
            await _safe_send_ephemeral(interaction, "This hand is over.")
            return
        if interaction.user.id != self.turn_user_id:
            await _safe_send_ephemeral(interaction, f"Wait for <@{self.turn_user_id}>'s turn.")
            return

        if self.p2 is None:
            self.summary = f"🏳️ {self.p1.mention} surrendered the hand."
            self.turn_user_id = None
            self.finished = True
            self._attach_postgame_controls(row=1)
        else:
            loser = self.p1 if self.turn_user_id == self.p1.id else self.p2
            winner = self.p2 if loser.id == self.p1.id else self.p1
            self.winner_user, self.loser_user = winner, loser
            self.summary = f"🏳️ {loser.mention} surrendered. 🏆 **{winner.mention} wins!**"
            self.turn_user_id = None
            self.finished = True
            self._attach_postgame_controls(row=1)

        await self._finalize_and_edit(interaction)


# ---------------------------------------------------------------------------
# 4. Number Guess
# ---------------------------------------------------------------------------

class NumberGuessModal(discord.ui.Modal):
    def __init__(self, game: "NumberGuessView"):
        super().__init__(title=f"Guess Number (1–{game.max_num})")
        self.game = game
        self.guess_input = discord.ui.TextInput(
            label=f"Enter a number (1 to {game.max_num})",
            placeholder=str(game.max_num // 2),
            min_length=1,
            max_length=5,
            required=True,
        )
        self.add_item(self.guess_input)

    async def on_submit(self, interaction: discord.Interaction):
        await self.game.handle_guess(interaction, self.guess_input.value)


class NumberGuessView(BaseMinigameView):
    def __init__(self, bot: commands.Bot | None, p1: discord.abc.User, p2: discord.abc.User | None, rules: GameRules):
        self.max_num = rules.ng_max
        self.max_attempts = rules.ng_attempts
        self.secret = random.randint(1, self.max_num)
        self.p1_turn = True
        self.low_bound = 1
        self.high_bound = self.max_num
        self.history: list[str] = []
        self.summary = ""
        super().__init__(bot, p1, p2, rules)

    def _current_active_user_id(self) -> int | None:
        if self.p2 is None:
            return self.p1.id
        return self.p1.id if self.p1_turn else self.p2.id

    @property
    def current_player(self) -> discord.abc.User:
        if self.p2 is None:
            return self.p1
        return self.p1 if self.p1_turn else self.p2

    def build_embed(self, extra_note: str = "") -> discord.Embed:
        recent = "\n".join(self.history[-8:]) if self.history else "*No guesses yet.*"
        if self.finished:
            return make_embed(
                f"🔢 Number Guess (1–{self.max_num:,}) — Complete",
                f"**Rules:** {self.rules.summary_text()}\n\n{self.summary}{extra_note}\n\n**Log:**\n{recent}",
                XM_SUCCESS,
            )
        range_hint = f"`{self.low_bound:,} – {self.high_bound:,}`"
        if self.p2 is None:
            left = self.max_attempts - len(self.history)
            return make_embed(
                f"🔢 Number Guess (1–{self.max_num:,} Solo)",
                f"**Player:** {self.p1.mention} • **Tries Left:** `{left}/{self.max_attempts}`\n"
                f"**Narrowed Range:** {range_hint} • *10m inactivity limit*\n\n**Log:**\n{recent}",
                XM_PRIMARY,
            )
        return make_embed(
            f"🔢 Number Guess Duel (1–{self.max_num:,})",
            f"**P1:** {self.p1.mention} • **P2:** {self.p2.mention}\n"
            f"**Turn:** {self.current_player.mention} • **Range:** {range_hint} • *10m inactivity limit*\n\n**Log:**\n{recent}",
            XM_PRIMARY,
        )

    async def handle_guess(self, interaction: discord.Interaction, raw: str):
        if self.finished:
            await _safe_send_ephemeral(interaction, "This game has already ended.")
            return
        if interaction.user.id != self.current_player.id:
            await _safe_send_ephemeral(interaction, f"Wait for {self.current_player.mention}'s turn.")
            return
        cleaned = raw.strip()
        if not cleaned.isdigit() or not (1 <= int(cleaned) <= self.max_num):
            await _safe_send_ephemeral(interaction, f"Enter a whole number between `1` and `{self.max_num}`.")
            return

        val = int(cleaned)
        elo_note = ""
        if val == self.secret:
            self.history.append(f"🎯 **{interaction.user.display_name}:** `{val}` — **EXACT MATCH!**")
            self.finished = True
            self.summary = f"🏆 **{interaction.user.mention}** guessed **`{self.secret}`**!"
            self._attach_postgame_controls(row=1)
            if self.p2 is not None:
                winner = interaction.user
                loser = self.p2 if winner.id == self.p1.id else self.p1
                elo_note = await record_competitive_outcome(
                    self.bot,
                    p1=self.p1,
                    p2=self.p2,
                    winner=winner,
                    loser=loser,
                    difficulty_mult=self.rules.difficulty_multiplier(),
                )
            else:
                elo_note = "\n🎮 *Solo win — 0 Elo changed.*"
        else:
            if val < self.secret:
                self.low_bound = max(self.low_bound, val + 1)
                hint = "Higher ⬆️"
            else:
                self.high_bound = min(self.high_bound, val - 1)
                hint = "Lower ⬇️"
            self.history.append(f"• **{interaction.user.display_name}:** `{val}` → {hint}")
            if self.p2 is None and len(self.history) >= self.max_attempts:
                self.finished = True
                self.summary = f"💥 Out of guesses! Secret number was **`{self.secret}`**.\n🎮 *Solo match — 0 Elo changed.*"
                self._attach_postgame_controls(row=1)
            elif self.p2 is not None:
                self.p1_turn = not self.p1_turn
                self._reset_inactivity_timer()
            else:
                self._reset_inactivity_timer()

        await interaction.response.edit_message(embed=self.build_embed(extra_note=elo_note), view=self)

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
# 5. Slots
# ---------------------------------------------------------------------------

class SlotsView(BaseMinigameView):
    def __init__(self, bot: commands.Bot | None, p1: discord.abc.User, p2: discord.abc.User | None, rules: GameRules):
        self.reels = rules.slots_reels
        self.mode = rules.slots_mode
        self.p1_spin: list[str] | None = None
        self.p2_spin: list[str] | None = None
        self.summary = ""
        super().__init__(bot, p1, p2, rules)

    def _current_active_user_id(self) -> int | None:
        if self.p2 is None:
            return None if self.p1_spin is not None else self.p1.id
        if self.p1_spin is None:
            return self.p1.id
        if self.p2_spin is None:
            return self.p2.id
        return None

    def _roll_reels(self) -> list[str]:
        return random.choices(SLOT_SYMBOLS, weights=SLOT_WEIGHTS, k=self.reels)

    def _score_spin(self, spin: list[str]) -> tuple[int, str]:
        counts = Counter(spin)
        top_sym, top_cnt = counts.most_common(1)[0]
        sym_rank = SLOT_SYMBOLS.index(top_sym) + 1
        if top_cnt == self.reels:
            return 100 + sym_rank * 15, f"**JACKPOT ({top_cnt}× {top_sym})**"
        if self.mode == "any" and top_cnt >= 2:
            return top_cnt * 15 + sym_rank * 3, f"**{top_cnt}× {top_sym}**"
        return sym_rank, f"High {top_sym}"

    def _format_spin(self, spin: list[str] | None) -> str:
        return " | ".join(["❓"] * self.reels) if spin is None else " | ".join(spin)

    def build_embed(self, extra_note: str = "") -> discord.Embed:
        if self.p2 is None:
            desc = (
                f"**Player:** {self.p1.mention}\n"
                f"**Rules:** {self.rules.summary_text()} • *10m inactivity limit*\n\n"
                f"🎰 `[ {self._format_spin(self.p1_spin)} ]`\n\n"
                f"{self.summary if self.finished else 'Pull the lever with **Spin Reels**!'}{extra_note}"
            )
            return make_embed("🎰 Slots", desc, XM_SUCCESS if self.finished else XM_PRIMARY)

        desc = (
            f"**P1:** {self.p1.mention} → `[ {self._format_spin(self.p1_spin)} ]`\n"
            f"**P2:** {self.p2.mention} → `[ {self._format_spin(self.p2_spin)} ]`\n"
            f"**Rules:** {self.rules.summary_text()} • *10m inactivity limit*\n\n"
            f"{self.summary if self.finished else 'Both players click **Spin Reels**!'}{extra_note}"
        )
        return make_embed("🎰 Slots Duel", desc, XM_SUCCESS if self.finished else XM_PRIMARY)

    @discord.ui.button(label="Spin Reels", emoji="🎰", style=discord.ButtonStyle.success, row=0)
    async def spin_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        if self.finished:
            await _safe_send_ephemeral(interaction, "This Slots round is complete.")
            return

        uid = interaction.user.id
        elo_note = ""

        if self.p2 is None:
            if uid != self.p1.id:
                await _safe_send_ephemeral(interaction, "Only Player 1 can spin this machine.")
                return
            self.p1_spin = self._roll_reels()
            score, label = self._score_spin(self.p1_spin)
            won = score >= 30
            self.finished = True
            self.summary = f"{'🏆 **HIT!**' if won else '💀 **No Match**'} — {label}\n🎮 *Solo spin — 0 Elo changed.*"
            self._attach_postgame_controls(row=1)
            await interaction.response.edit_message(embed=self.build_embed(), view=self)
            return

        if uid == self.p1.id:
            if self.p1_spin is not None:
                await _safe_send_ephemeral(interaction, "You already spun your reels!")
                return
            self.p1_spin = self._roll_reels()
        elif uid == self.p2.id:
            if self.p2_spin is not None:
                await _safe_send_ephemeral(interaction, "You already spun your reels!")
                return
            self.p2_spin = self._roll_reels()
        else:
            await _safe_send_ephemeral(interaction, "You are not a player in this Slots duel.")
            return

        if self.p1_spin is not None and self.p2_spin is not None:
            s1, l1 = self._score_spin(self.p1_spin)
            s2, l2 = self._score_spin(self.p2_spin)
            self.finished = True
            self._attach_postgame_controls(row=1)
            if s1 > s2:
                self.summary = f"🏆 **{self.p1.mention} wins!** ({l1} vs {l2})"
                elo_note = await record_competitive_outcome(
                    self.bot, p1=self.p1, p2=self.p2, winner=self.p1, loser=self.p2, difficulty_mult=self.rules.difficulty_multiplier()
                )
            elif s2 > s1:
                self.summary = f"🏆 **{self.p2.mention} wins!** ({l2} vs {l1})"
                elo_note = await record_competitive_outcome(
                    self.bot, p1=self.p1, p2=self.p2, winner=self.p2, loser=self.p1, difficulty_mult=self.rules.difficulty_multiplier()
                )
            else:
                self.summary = f"🤝 **Tie!** ({l1})"
                elo_note = "\n🤝 *Tie — no Elo changed.*"
        else:
            self._reset_inactivity_timer()

        await interaction.response.edit_message(embed=self.build_embed(extra_note=elo_note), view=self)


# ---------------------------------------------------------------------------
# 6. Poker (5-Card Draw)
# ---------------------------------------------------------------------------

def _eval_5card(hand: list[str], wild_deuces: bool = False) -> tuple[int, list[int]]:
    def _eval_plain(cards: list[str]) -> tuple[int, list[int]]:
        vals = sorted([POKER_RANK_ORDER[c[:-1]] for c in cards], reverse=True)
        suits = [c[-1] for c in cards]
        is_flush = len(set(suits)) == 1
        unique_vals = sorted(set(vals), reverse=True)
        is_straight = False
        straight_high = 0
        if len(unique_vals) == 5:
            if unique_vals[0] - unique_vals[4] == 4:
                is_straight = True
                straight_high = unique_vals[0]
            elif unique_vals == [14, 5, 4, 3, 2]:
                is_straight = True
                straight_high = 5

        counts = Counter(vals)
        grouped = sorted(counts.items(), key=lambda x: (x[1], x[0]), reverse=True)
        freq = [g[1] for g in grouped]
        ordered_ranks = [g[0] for g in grouped]

        if freq[0] == 5:
            return 9, ordered_ranks
        if is_straight and is_flush:
            return 8, [straight_high]
        if freq[0] == 4:
            return 7, ordered_ranks
        if freq == [3, 2]:
            return 6, ordered_ranks
        if is_flush:
            return 5, vals
        if is_straight:
            return 4, [straight_high]
        if freq[0] == 3:
            return 3, ordered_ranks
        if freq == [2, 2, 1]:
            return 2, ordered_ranks
        if freq[0] == 2:
            return 1, ordered_ranks
        return 0, vals

    if not wild_deuces:
        return _eval_plain(hand)

    deuces = [c for c in hand if c[:-1] == "2"]
    non_deuces = [c for c in hand if c[:-1] != "2"]
    if not deuces:
        return _eval_plain(hand)
    if len(deuces) >= 4:
        return 9, [14]

    best = (-1, [0])
    target_suit = non_deuces[0][-1] if non_deuces else "♠"
    subs = list(dict.fromkeys([f"{r}{target_suit}" for r in RANKS if r != "2"] + [f"{r}♥" for r in RANKS if r != "2"]))

    def _search(idx: int, current: list[str]):
        nonlocal best
        if idx == len(deuces):
            score = _eval_plain(non_deuces + current)
            if score > best:
                best = score
            return
        for c in subs:
            _search(idx + 1, current + [c])

    _search(0, [])
    return best


class PokerDiscardModal(discord.ui.Modal):
    def __init__(self, game: "PokerDrawView", is_p1: bool):
        super().__init__(title=f"Discard up to {game.max_discards} Cards")
        self.game = game
        self.is_p1 = is_p1
        self.discard_field = discord.ui.TextInput(
            label="Card positions (1–5) or 'none'",
            placeholder="e.g. 2 4 5  (or type none to keep all)",
            min_length=1,
            max_length=15,
            required=True,
        )
        self.add_item(self.discard_field)

    async def on_submit(self, interaction: discord.Interaction):
        await self.game.apply_discard(interaction, self.is_p1, self.discard_field.value)


class PokerDrawView(BaseMinigameView):
    def __init__(self, bot: commands.Bot | None, p1: discord.abc.User, p2: discord.abc.User | None, rules: GameRules):
        self.max_discards = rules.poker_max_discards
        self.wild_deuces = rules.poker_wild_deuces
        self.deck = _new_shoe(1)

        self.p1_hand = [self.deck.pop() for _ in range(5)]
        self.p1_ready = False

        self.p2_hand = [self.deck.pop() for _ in range(5)] if p2 else []
        self.p2_ready = False if p2 else True

        self.house_hand = [self.deck.pop() for _ in range(5)] if not p2 else []
        self.summary = ""
        super().__init__(bot, p1, p2, rules)

    def _current_active_user_id(self) -> int | None:
        if not self.p1_ready:
            return self.p1.id
        if self.p2 is not None and not self.p2_ready:
            return self.p2.id
        return None

    def _fmt_cards(self, cards: list[str], numbered: bool = False) -> str:
        if numbered:
            return "  ".join(f"`[{i+1}] {c}`" for i, c in enumerate(cards))
        return " ".join(f"`{c}`" for c in cards)

    def _house_auto_draw(self) -> None:
        if self.max_discards <= 0:
            return
        counts = Counter(c[:-1] for c in self.house_hand)
        keep = [c for c in self.house_hand if counts[c[:-1]] >= 2 or (self.wild_deuces and c[:-1] == "2")]
        swaps = min(self.max_discards, 5 - len(keep))
        new_hand = keep + [c for c in self.house_hand if c not in keep][swaps:]
        while len(new_hand) < 5:
            new_hand.append(self.deck.pop())
        self.house_hand = new_hand

    async def apply_discard(self, interaction: discord.Interaction, is_p1: bool, raw: str, via_modal: bool = True):
        expected_id = self.p1.id if is_p1 else (self.p2.id if self.p2 else -1)
        if interaction.user.id != expected_id:
            await _safe_send_ephemeral(interaction, "This hand prompt belongs to another player.")
            return
        if self.finished:
            await _safe_send_ephemeral(interaction, "This Poker hand is already finished.")
            return
        if (is_p1 and self.p1_ready) or (not is_p1 and self.p2_ready):
            await _safe_send_ephemeral(interaction, "You already locked in your final hand.")
            return

        cleaned = raw.strip().lower()
        indices: set[int] = set()
        if cleaned not in {"none", "0", "stand", "keep"}:
            for tok in cleaned.replace(",", " ").split():
                if not tok.isdigit() or not (1 <= int(tok) <= 5):
                    await _safe_send_ephemeral(interaction, "Enter card numbers `1–5` (e.g. `1 3`) or `none`.")
                    return
                indices.add(int(tok) - 1)
            if len(indices) > self.max_discards:
                await _safe_send_ephemeral(interaction, f"You can discard at most **{self.max_discards}** cards.")
                return

        hand = self.p1_hand if is_p1 else self.p2_hand
        for idx in sorted(indices):
            hand[idx] = self.deck.pop()

        if is_p1:
            self.p1_ready = True
        else:
            self.p2_ready = True

        if via_modal:
            await _safe_send_ephemeral(interaction, f"✅ Final Hand Locked: {self._fmt_cards(hand)}")

        elo_note = ""
        if self.p1_ready and self.p2_ready:
            self.finished = True
            self._attach_postgame_controls(row=1)
            s1 = _eval_5card(self.p1_hand, self.wild_deuces)
            name1 = POKER_HAND_NAMES[s1[0]]

            if self.p2 is None:
                self._house_auto_draw()
                sh = _eval_5card(self.house_hand, self.wild_deuces)
                nameh = POKER_HAND_NAMES[sh[0]]
                if s1 > sh:
                    self.summary = f"🏆 **{self.p1.mention} wins!** (`{name1}` vs House `{nameh}`)\n🎮 *Solo hand — 0 Elo changed.*"
                elif sh > s1:
                    self.summary = f"♠️ House wins (`{nameh}` vs `{name1}`).\n🎮 *Solo hand — 0 Elo changed.*"
                else:
                    self.summary = f"🤝 **Split Pot!** Both hold `{name1}`.\n🎮 *Solo hand — 0 Elo changed.*"
            else:
                s2 = _eval_5card(self.p2_hand, self.wild_deuces)
                name2 = POKER_HAND_NAMES[s2[0]]
                if s1 > s2:
                    self.summary = f"🏆 **{self.p1.mention} wins!** (`{name1}` vs `{name2}`)"
                    elo_note = await record_competitive_outcome(
                        self.bot, p1=self.p1, p2=self.p2, winner=self.p1, loser=self.p2, difficulty_mult=self.rules.difficulty_multiplier()
                    )
                elif s2 > s1:
                    self.summary = f"🏆 **{self.p2.mention} wins!** (`{name2}` vs `{name1}`)"
                    elo_note = await record_competitive_outcome(
                        self.bot, p1=self.p1, p2=self.p2, winner=self.p2, loser=self.p1, difficulty_mult=self.rules.difficulty_multiplier()
                    )
                else:
                    self.summary = f"🤝 **Split Pot!** Both hold `{name1}`."
                    elo_note = "\n🤝 *Tie — no Elo changed.*"
        else:
            self._reset_inactivity_timer()

        if via_modal and self.message is not None:
            try:
                await self.message.edit(embed=self.build_embed(extra_note=elo_note), view=self)
            except discord.HTTPException:
                pass
        elif not via_modal:
            await interaction.response.edit_message(embed=self.build_embed(extra_note=elo_note), view=self)

    def build_embed(self, extra_note: str = "") -> discord.Embed:
        if self.finished:
            if self.p2 is None:
                body = (
                    f"**{self.p1.display_name}:** {self._fmt_cards(self.p1_hand)} — **{POKER_HAND_NAMES[_eval_5card(self.p1_hand, self.wild_deuces)[0]]}**\n"
                    f"**House:** {self._fmt_cards(self.house_hand)} — **{POKER_HAND_NAMES[_eval_5card(self.house_hand, self.wild_deuces)[0]]}**"
                )
            else:
                body = (
                    f"**{self.p1.display_name}:** {self._fmt_cards(self.p1_hand)} — **{POKER_HAND_NAMES[_eval_5card(self.p1_hand, self.wild_deuces)[0]]}**\n"
                    f"**{self.p2.display_name}:** {self._fmt_cards(self.p2_hand)} — **{POKER_HAND_NAMES[_eval_5card(self.p2_hand, self.wild_deuces)[0]]}**"
                )
            return make_embed("♠️ Poker (5-Card Draw) — Showdown", f"**Rules:** {self.rules.summary_text()}\n\n{body}\n\n{self.summary}{extra_note}", XM_SUCCESS)

        p1_st = "✅ Locked" if self.p1_ready else "⏳ Drawing"
        opp_line = "" if self.p2 is None else f"**P2:** {self.p2.mention} ({'✅ Locked' if self.p2_ready else '⏳ Drawing'})\n"
        return make_embed(
            "♠️ Poker (5-Card Draw)",
            f"**P1:** {self.p1.mention} ({p1_st})\n{opp_line}"
            f"**Rules:** {self.rules.summary_text()} • *10m inactivity limit*\n\n"
            f"Use **View Hand** to check cards privately, then **Discard / Lock** or **Stand Pat**.",
            XM_PRIMARY,
        )

    @discord.ui.button(label="View Hand", emoji="👀", style=discord.ButtonStyle.secondary, row=0)
    async def view_hand_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        uid = interaction.user.id
        if uid == self.p1.id:
            await _safe_send_ephemeral(interaction, f"**Your Cards:** {self._fmt_cards(self.p1_hand, numbered=True)}")
        elif self.p2 and uid == self.p2.id:
            await _safe_send_ephemeral(interaction, f"**Your Cards:** {self._fmt_cards(self.p2_hand, numbered=True)}")
        else:
            await _safe_send_ephemeral(interaction, "You are not seated at this Poker table.")

    @discord.ui.button(label="Discard / Lock", emoji="🃏", style=discord.ButtonStyle.primary, row=0)
    async def draw_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        if self.finished:
            await _safe_send_ephemeral(interaction, "This hand is already finished.")
            return
        uid = interaction.user.id
        if uid == self.p1.id:
            if self.p1_ready:
                await _safe_send_ephemeral(interaction, "Your hand is already locked.")
                return
            await interaction.response.send_modal(PokerDiscardModal(self, is_p1=True))
        elif self.p2 and uid == self.p2.id:
            if self.p2_ready:
                await _safe_send_ephemeral(interaction, "Your hand is already locked.")
                return
            await interaction.response.send_modal(PokerDiscardModal(self, is_p1=False))
        else:
            await _safe_send_ephemeral(interaction, "You are not seated at this Poker table.")

    @discord.ui.button(label="Stand Pat", emoji="✋", style=discord.ButtonStyle.success, row=0)
    async def stand_pat_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        if self.finished:
            await _safe_send_ephemeral(interaction, "This hand is already finished.")
            return
        uid = interaction.user.id
        if uid == self.p1.id:
            await self.apply_discard(interaction, is_p1=True, raw="none", via_modal=False)
        elif self.p2 and uid == self.p2.id:
            await self.apply_discard(interaction, is_p1=False, raw="none", via_modal=False)
        else:
            await _safe_send_ephemeral(interaction, "You are not seated at this Poker table.")


# ---------------------------------------------------------------------------
# 7. Coinflip
# ---------------------------------------------------------------------------

class CoinflipView(BaseMinigameView):
    def __init__(self, bot: commands.Bot | None, p1: discord.abc.User, p2: discord.abc.User | None, rules: GameRules):
        self.best_of = rules.cf_best_of
        self.needed_wins = (self.best_of // 2) + 1
        self.p1_score = 0
        self.p2_score = 0
        self.round_num = 1
        self.last_flip_note = "Call **Heads** or **Tails** to start!"
        self.summary = ""
        super().__init__(bot, p1, p2, rules)

    def _current_active_user_id(self) -> int | None:
        return None if self.finished else self.p1.id

    def build_embed(self, extra_note: str = "") -> discord.Embed:
        opp_name = self.p2.display_name if self.p2 else "House"
        header = (
            f"**{self.p1.display_name}:** `{self.p1_score}` • **{opp_name}:** `{self.p2_score}` *(First to `{self.needed_wins}`)*\n"
            f"**Rules:** {self.rules.summary_text()} • *10m inactivity limit*\n\n"
            f"{self.last_flip_note}"
        )
        if self.finished:
            return make_embed(f"🪙 Coinflip (Bo{self.best_of}) — Final", f"{header}\n\n{self.summary}{extra_note}", XM_SUCCESS)
        return make_embed(f"🪙 Coinflip — Round {self.round_num} (Bo{self.best_of})", f"{header}\n\n{self.p1.mention}, call **Heads** or **Tails**!", XM_PRIMARY)

    async def _flip(self, interaction: discord.Interaction, call: Literal["heads", "tails"]):
        if self.finished:
            await _safe_send_ephemeral(interaction, "This Coinflip series is over.")
            return
        if interaction.user.id != self.p1.id:
            await _safe_send_ephemeral(interaction, f"Only {self.p1.mention} calls the coin.")
            return

        outcome: Literal["heads", "tails"] = random.choice(["heads", "tails"])
        p1_hit = call == outcome
        if p1_hit:
            self.p1_score += 1
        else:
            self.p2_score += 1

        opp_label = self.p2.mention if self.p2 else "House"
        self.last_flip_note = (
            f"🪙 Round {self.round_num}: **{outcome.title()}** — "
            f"{f'✅ {self.p1.mention} scored!' if p1_hit else f'❌ {opp_label} scored!'}"
        )
        self.round_num += 1

        elo_note = ""
        if self.p1_score >= self.needed_wins or self.p2_score >= self.needed_wins:
            self.finished = True
            self._attach_postgame_controls(row=1)
            p1_won = self.p1_score > self.p2_score
            if self.p2 is None:
                self.summary = (
                    f"🏆 **{self.p1.mention} wins the series!**\n🎮 *Solo series — 0 Elo changed.*"
                    if p1_won
                    else "💀 **House wins the series!**\n🎮 *Solo series — 0 Elo changed.*"
                )
            else:
                winner = self.p1 if p1_won else self.p2
                loser = self.p2 if p1_won else self.p1
                self.summary = f"🏆 **{winner.mention} wins the series!**"
                elo_note = await record_competitive_outcome(
                    self.bot, p1=self.p1, p2=self.p2, winner=winner, loser=loser, difficulty_mult=self.rules.difficulty_multiplier()
                )
        else:
            self._reset_inactivity_timer()

        await interaction.response.edit_message(embed=self.build_embed(extra_note=elo_note), view=self)

    @discord.ui.button(label="Heads", style=discord.ButtonStyle.primary, row=0)
    async def heads_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._flip(interaction, "heads")

    @discord.ui.button(label="Tails", style=discord.ButtonStyle.secondary, row=0)
    async def tails_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._flip(interaction, "tails")


# ---------------------------------------------------------------------------
# Launcher & P1-Only Customizable Lobby
# ---------------------------------------------------------------------------

async def _launch_game_on_message(
    interaction: discord.Interaction,
    bot: commands.Bot | None,
    p1: discord.abc.User,
    p2: discord.abc.User | None,
    rules: GameRules,
) -> bool:
    game_key = rules.game_key
    if game_key in TWO_PLAYER_ONLY_GAMES and p2 is None:
        await _safe_send_ephemeral(interaction, f"**{_game_title(game_key)}** requires Player 2 to join before starting.")
        return False

    if p2 is not None and p2.id == p1.id and game_key in TWO_PLAYER_ONLY_GAMES:
        await _safe_send_ephemeral(interaction, "Player 1 and Player 2 must be different users.")
        return False

    view: BaseMinigameView
    if game_key == "connect4":
        assert p2 is not None
        view = ConnectGameView(bot, p1, p2, rules)
    elif game_key == "tictactoe":
        assert p2 is not None
        view = TicTacToeView(bot, p1, p2, rules)
    elif game_key == "blackjack":
        view = BlackjackView(bot, p1, p2, rules)
    elif game_key == "numberguess":
        view = NumberGuessView(bot, p1, p2, rules)
    elif game_key == "slots":
        view = SlotsView(bot, p1, p2, rules)
    elif game_key == "poker":
        view = PokerDrawView(bot, p1, p2, rules)
    elif game_key == "coinflip":
        view = CoinflipView(bot, p1, p2, rules)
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
    def __init__(self, selected_key: str, has_p2: bool):
        options = [
            discord.SelectOption(
                label=_game_title(g),
                value=g,
                emoji=_game_emoji(g),
                default=(g == selected_key),
                description="2P required (Elo)" if (g in TWO_PLAYER_ONLY_GAMES and not has_p2) else ("1v1 Elo • Solo 0 Elo" if has_p2 else "Solo 0 Elo • 1v1 Elo"),
            )
            for g in GAME_KEYS
        ]
        super().__init__(
            placeholder="Player 1: Select a minigame...",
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
                f"Only Player 1 ({lobby.p1.mention}) can select or customize games in this menu.",
            )
            return

        chosen = self.values[0]
        if chosen != lobby.selected_game:
            lobby.selected_game = chosen
            lobby.rules = GameRules(game_key=chosen, modified=False)
        lobby._rebuild_ui()
        await interaction.response.edit_message(embed=lobby.build_embed(), view=lobby)


class MinigameLobbyView(discord.ui.View):
    def __init__(
        self,
        bot: commands.Bot | None,
        p1: discord.abc.User,
        p2: discord.abc.User | None = None,
        stats_cache: dict[int, PlayerStats] | None = None,
    ):
        super().__init__(timeout=INACTIVITY_TIMEOUT_SECONDS)
        self.bot = bot
        self.p1 = p1
        self.p2 = p2
        self.stats_cache: dict[int, PlayerStats] = stats_cache or {}
        self.selected_game: str = "connect4"
        self.rules: GameRules = GameRules(game_key="connect4", modified=False)
        self.closed = False
        self.message: discord.Message | None = None
        self._rebuild_ui()

    def _rebuild_ui(self):
        self.clear_items()
        if self.closed:
            return

        self.add_item(GameSelectMenu(selected_key=self.selected_game, has_p2=self.p2 is not None))

        needs_p2 = self.selected_game in TWO_PLAYER_ONLY_GAMES and self.p2 is None
        start_btn = discord.ui.Button(
            label="Start Modified" if self.rules.modified else "Start Default",
            emoji="▶️",
            style=discord.ButtonStyle.success,
            disabled=needs_p2,
            row=1,
        )
        start_btn.callback = self._on_start
        self.add_item(start_btn)

        preset_btn = discord.ui.Button(label="Cycle Preset", emoji="🎛️", style=discord.ButtonStyle.primary, row=1)
        preset_btn.callback = self._on_preset
        self.add_item(preset_btn)

        mod_btn = discord.ui.Button(label="Custom Rules", emoji="⚙️", style=discord.ButtonStyle.secondary, row=1)
        mod_btn.callback = self._on_modify
        self.add_item(mod_btn)

        if self.rules.modified:
            reset_btn = discord.ui.Button(label="Reset", emoji="↩️", style=discord.ButtonStyle.secondary, row=1)
            reset_btn.callback = self._on_reset_rules
            self.add_item(reset_btn)

        if self.p2 is None:
            join_btn = discord.ui.Button(label="Join as Player 2", emoji="🎮", style=discord.ButtonStyle.success, row=2)
            join_btn.callback = self._on_join
            self.add_item(join_btn)
        else:
            leave_btn = discord.ui.Button(label="Leave Seat (P2)", emoji="🚪", style=discord.ButtonStyle.secondary, row=2)
            leave_btn.callback = self._on_leave_p2
            self.add_item(leave_btn)

        refresh_btn = discord.ui.Button(label="Refresh Stats", emoji="🔄", style=discord.ButtonStyle.secondary, row=2)
        refresh_btn.callback = self._on_refresh_stats
        self.add_item(refresh_btn)

        cancel_btn = discord.ui.Button(label="Close", emoji="✖️", style=discord.ButtonStyle.danger, row=2)
        cancel_btn.callback = self._on_cancel
        self.add_item(cancel_btn)

    def build_embed(self) -> discord.Embed:
        if self.closed:
            return make_embed("🎮 Minigame Menu Closed", "This lobby was closed.", XM_ERROR)

        p1_stat, p1_rank = _get_player_stat_and_rank(self.stats_cache, self.p1.id)
        p1_card = f"{self.p1.mention}\n{_format_lobby_player_card(p1_stat, p1_rank)}"

        if self.p2 is not None:
            p2_stat, p2_rank = _get_player_stat_and_rank(self.stats_cache, self.p2.id)
            p2_card = f"{self.p2.mention}\n{_format_lobby_player_card(p2_stat, p2_rank)}"
            win_gain, lose_drop = _compute_1v1_elo_deltas(
                p1_stat.elo, p2_stat.elo, self.rules.difficulty_multiplier()
            )
            stakes_line = f"⚔️ **Competitive 1v1 Stakes ({self.p1.display_name}):** `+{win_gain}` Elo on win / `{lose_drop}` Elo on loss"
        else:
            p2_card = "*Open Seat*\nClick **Join as Player 2** for competitive 1v1 Elo.\n*(Solo mode = 0 Elo)*"
            stakes_line = "🎯 **Solo Mode:** `0` Elo (Elo only changes in competitive 1v1 matches)"

        needs_p2 = self.selected_game in TWO_PLAYER_ONLY_GAMES and self.p2 is None
        banner = (
            f"⚠️ **{_game_title(self.selected_game)}** needs **Player 2** to join first."
            if needs_p2
            else f"✅ **Ready!** {self.p1.mention} controls game & rule customization • **10m** turn timer."
        )

        fields = [
            ("👤 Player 1", p1_card, True),
            ("👥 Player 2", p2_card, True),
            (
                f"{_game_emoji(self.selected_game)} {_game_title(self.selected_game)}",
                f"**Rules:** {self.rules.summary_text()}\n"
                f"**Difficulty:** {self.rules.difficulty_bar()}\n"
                f"{stakes_line}",
                False,
            ),
        ]

        return make_embed(
            "🎮 X Management — Minigame Lobby",
            banner,
            XM_SUCCESS if not needs_p2 else XM_PRIMARY,
            fields=fields,
        )

    async def _on_preset(self, interaction: discord.Interaction):
        if interaction.user.id != self.p1.id:
            await _safe_send_ephemeral(interaction, f"Only Player 1 ({self.p1.mention}) can change presets.")
            return
        self.rules.cycle_preset()
        self._rebuild_ui()
        await interaction.response.edit_message(embed=self.build_embed(), view=self)

    async def _on_modify(self, interaction: discord.Interaction):
        if interaction.user.id != self.p1.id:
            await _safe_send_ephemeral(interaction, f"Only Player 1 ({self.p1.mention}) can modify game rules.")
            return
        await interaction.response.send_modal(RuleModifierModal(self, self.selected_game))

    async def _on_reset_rules(self, interaction: discord.Interaction):
        if interaction.user.id != self.p1.id:
            await _safe_send_ephemeral(interaction, f"Only Player 1 ({self.p1.mention}) can reset rules.")
            return
        self.rules = GameRules(game_key=self.selected_game, modified=False)
        self._rebuild_ui()
        await interaction.response.edit_message(embed=self.build_embed(), view=self)

    async def _on_start(self, interaction: discord.Interaction):
        if interaction.user.id != self.p1.id:
            await _safe_send_ephemeral(interaction, f"Only Player 1 ({self.p1.mention}) can start the game.")
            return
        started = await _launch_game_on_message(interaction, self.bot, self.p1, self.p2, self.rules)
        if started:
            self.stop()

    async def _on_join(self, interaction: discord.Interaction):
        if interaction.user.id == self.p1.id:
            await _safe_send_ephemeral(interaction, "You are already Player 1!")
            return
        if self.p2 is not None:
            await _safe_send_ephemeral(interaction, f"{self.p2.mention} already joined as Player 2.")
            return
        self.p2 = interaction.user
        _, _, fresh_stats = await _load_channel_leaderboard(self.bot)
        self.stats_cache = fresh_stats
        self._rebuild_ui()
        await interaction.response.edit_message(embed=self.build_embed(), view=self)

    async def _on_leave_p2(self, interaction: discord.Interaction):
        if self.p2 is None or interaction.user.id not in {self.p2.id, self.p1.id}:
            await _safe_send_ephemeral(interaction, "Only Player 1 or Player 2 can clear Player 2.")
            return
        self.p2 = None
        self._rebuild_ui()
        await interaction.response.edit_message(embed=self.build_embed(), view=self)

    async def _on_refresh_stats(self, interaction: discord.Interaction):
        allowed = {self.p1.id} | ({self.p2.id} if self.p2 else set())
        if interaction.user.id not in allowed:
            await _safe_send_ephemeral(interaction, "Only players in this lobby can refresh stats.")
            return
        _, _, fresh_stats = await _load_channel_leaderboard(self.bot)
        self.stats_cache = fresh_stats
        await interaction.response.edit_message(embed=self.build_embed(), view=self)

    async def _on_cancel(self, interaction: discord.Interaction):
        if interaction.user.id != self.p1.id:
            await _safe_send_ephemeral(interaction, f"Only Player 1 ({self.p1.mention}) can close this menu.")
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
                    embed=make_embed("🎮 Minigame Menu Expired", "Menu closed after 10 minutes of inactivity.", XM_ERROR),
                    view=self,
                )
            except discord.HTTPException:
                pass


# ---------------------------------------------------------------------------
# Cog Entrypoints
# ---------------------------------------------------------------------------

class Minigame(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    async def cog_load(self):
        self.bot.loop.create_task(self._init_leaderboard_channel())

    async def _init_leaderboard_channel(self):
        await self.bot.wait_until_ready()
        async with _LB_LOCK:
            channel, target_msg, stats_map = await _load_channel_leaderboard(self.bot)
            if channel is not None and target_msg is None:
                try:
                    await channel.send(content=_render_leaderboard_text(stats_map))
                except discord.HTTPException:
                    pass

    @commands.command(name="minigame", aliases=["mg", "games"])
    @commands.check(_prefix_minigame_check)
    async def minigame_prefix(self, ctx: commands.Context):
        """Open the minigame lobby."""
        _, _, stats_map = await _load_channel_leaderboard(self.bot)
        lobby = MinigameLobbyView(bot=self.bot, p1=ctx.author, p2=None, stats_cache=stats_map)
        sent = await ctx.send(embed=lobby.build_embed(), view=lobby)
        lobby.message = sent

    @app_commands.command(
        name="minigame",
        description="Open the minigame lobby to pick, customize, and play games.",
    )
    @app_commands.allowed_installs(guilds=True, users=True)
    @app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
    async def minigame_slash(self, interaction: discord.Interaction):
        uid = _get_interaction_user_id(interaction)
        allowed, reason = await _can_use_minigames(self.bot, uid, interaction.guild_id)
        if not allowed:
            await interaction.response.send_message(
                embed=make_embed("Minigames Unavailable", reason or "Access denied.", XM_WARNING),
                ephemeral=True,
            )
            return

        _, _, stats_map = await _load_channel_leaderboard(self.bot)
        lobby = MinigameLobbyView(bot=self.bot, p1=interaction.user, p2=None, stats_cache=stats_map)
        await interaction.response.send_message(embed=lobby.build_embed(), view=lobby)
        lobby.message = await interaction.original_response()

    @commands.command(name="leaderboard", aliases=["lb", "elo"])
    @commands.check(_prefix_minigame_check)
    async def leaderboard_prefix(self, ctx: commands.Context):
        """Display the competitive Elo leaderboard."""
        _, _, stats_map = await _load_channel_leaderboard(self.bot)
        await ctx.send(
            embed=make_embed(
                "🏆 Competitive Elo Leaderboard",
                _render_leaderboard_text(stats_map),
                XM_PRIMARY,
            )
        )

    @app_commands.command(
        name="leaderboard",
        description="View the competitive Elo leaderboard.",
    )
    @app_commands.allowed_installs(guilds=True, users=True)
    @app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
    async def leaderboard_slash(self, interaction: discord.Interaction):
        _, _, stats_map = await _load_channel_leaderboard(self.bot)
        await interaction.response.send_message(
            embed=make_embed(
                "🏆 Competitive Elo Leaderboard",
                _render_leaderboard_text(stats_map),
                XM_PRIMARY,
            )
        )

    @minigame_prefix.error
    async def minigame_prefix_error(self, ctx: commands.Context, error):
        if isinstance(error, commands.CheckFailure):
            return
        raise error


async def setup(bot: commands.Bot):
    await bot.add_cog(Minigame(bot))
