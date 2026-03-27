from maubot import Plugin, MessageEvent  # type: ignore
from maubot.handlers import command  # type: ignore
from datetime import date, timedelta
from typing import Optional, Dict, Any, List

# Database
class KmEntry:
    def __init__(self, user_id: str, days: int, timestamp: str):
        self.user_id = user_id
        self.days = days
        self.timestamp = timestamp

    @classmethod
    def from_row(cls, row: Dict[str, Any]):
        return cls(
            user_id=row["user_id"],
            days=row["days"],
            timestamp=row["timestamp"],
        )


class KmEntryManager:
    def __init__(self, db):
        self.db = db

    async def init_db(self) -> None:
        await self.db.execute(
            """
        CREATE TABLE IF NOT EXISTS km_entries (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id TEXT NOT NULL,
            days INTEGER NOT NULL,
            timestamp TEXT NOT NULL
        )
        """
        )

    async def add_entry(self, user_id: str, days: int) -> None:
        for i in range(days):
            current_day = date.today() + timedelta(days=i)
            current_day_str = current_day.isoformat()

            existing = await self.db.fetchrow(
                "SELECT * FROM km_entries WHERE user_id = ? AND timestamp = ?",
                user_id,
                current_day_str,
            )

            if not existing:
                await self.db.execute(
                    "INSERT INTO km_entries (user_id, days, timestamp) VALUES (?, ?, ?)",
                    user_id,
                    1,
                    current_day_str,
                )

    async def get_entries(self, user_id: str, days: int = 365) -> List[KmEntry]:
        cutoff_date = (date.today() - timedelta(days=days)).isoformat()
        rows = await self.db.fetch(
            "SELECT * FROM km_entries WHERE user_id = ? AND timestamp >= ? ORDER BY timestamp DESC",
            user_id,
            cutoff_date,
        )
        return [KmEntry.from_row(dict(row)) for row in rows]

    async def add_single(self, user_id: str, entry_date: str) -> bool:
        existing = await self.db.fetchrow(
            "SELECT * FROM km_entries WHERE user_id = ? AND timestamp = ?",
            user_id,
            entry_date,
        )

        if existing:
            return False

        await self.db.execute(
            "INSERT INTO km_entries (user_id, days, timestamp) VALUES (?, ?, ?)",
            user_id,
            1,
            entry_date,
        )
        return True

    async def remove_entry(self, user_id: str, entry_date: str) -> bool:
        existing = await self.db.fetchrow(
            "SELECT * FROM km_entries WHERE user_id = ? AND timestamp = ?",
            user_id,
            entry_date,
        )

        if existing:
            await self.db.execute(
                "DELETE FROM km_entries WHERE user_id = ? AND timestamp = ?",
                user_id,
                entry_date,
            )
            return True
        return False

# Bot
class KmTracker(Plugin):
    async def start(self) -> None:
        super().start()
        self.km_manager = KmEntryManager(self.database)
        await self.km_manager.init_db()

# Utilities

    def _format_day_symbol(self, is_logged: bool, is_weekend: bool) -> str:
        symbol = "+" if is_weekend else "·"
        return "x" if is_logged else symbol

    def _get_month_padding(self, start_date: date) -> List[str]:
        return [" "] * start_date.weekday()

    async def _build_list_message(
        self, sender_id: str, entries: List[KmEntry], list_days: int
    ) -> str:
        today = date.today()
        future_count = sum(
            1 for e in entries if date.fromisoformat(e.timestamp.split("T")[0]) > today
        )
        past_count = len(entries) - future_count

        message = f"{sender_id}'s logged km days ({len(entries)} total: {past_count} past {list_days} days, {future_count} in future):\n"
        for entry in entries:
            message += f"{entry.timestamp}\n"
        return message

    async def _build_visualize_message(
        self, sender_id: str, entries: List[KmEntry], list_days: int
    ) -> str:
        entry_dates = {entry.timestamp for entry in entries}
        today = date.today()
        start_date = today - timedelta(days=list_days)

        # Extend end_date to farthest future entry if within days limit
        end_date = today
        if entries:
            farthest_entry = max(
                date.fromisoformat(e.timestamp.split("T")[0]) for e in entries
            )
            days_from_today = (farthest_entry - today).days
            if 0 <= days_from_today <= list_days:
                end_date = farthest_entry

        message = f"{sender_id}'s KM calendar:\n```\n"
        current_date = start_date
        week_days = []
        current_month = None

        while current_date <= end_date:
            if current_month is None or current_date.month != current_month:
                if week_days:
                    message += " ".join(week_days) + "\n"
                    week_days = []
                current_month = current_date.month
                message += f"\n{current_date.strftime('%B %Y')}\n"

                if current_date != start_date or start_date.month == current_date.month:
                    week_days = self._get_month_padding(current_date)

            is_logged = current_date.isoformat() in entry_dates
            is_weekend = current_date.weekday() in (5, 6)
            week_days.append(self._format_day_symbol(is_logged, is_weekend))

            if current_date.weekday() == 6:
                message += " ".join(week_days) + "\n"
                week_days = []

            current_date += timedelta(days=1)

        if week_days:
            message += " ".join(week_days) + "\n"

        message += f"```\n x = logged, · = no entry, + = weekend ({len(entries)} total)"
        return message

    def _parse_days_argument(self, days: Optional[str], default: int) -> int:
        return int(days) if days and days.isdigit() else default

# Command handlers

    async def _handle_list(self, sender_id: str, days: Optional[str]) -> None:
        list_days = self._parse_days_argument(days, 365)
        entries = await self.km_manager.get_entries(sender_id, list_days)
        if not entries:
            await self.client.send_message(
                self.info.user_id, f"No KM entries found for {sender_id}"
            )
        else:
            message = await self._build_list_message(sender_id, entries, list_days)
            # Fallback to evt.reply if client not available

    async def _handle_visualize(self, sender_id: str, days: Optional[str]) -> str:
        list_days = self._parse_days_argument(days, 365)
        entries = await self.km_manager.get_entries(sender_id, list_days)
        if not entries:
            return f"No KM entries found for {sender_id}"
        return await self._build_visualize_message(sender_id, entries, list_days)

    async def _handle_add(self, sender_id: str, days: Optional[str]) -> str:
        if not days:
            return "Please specify the date to add (YYYY-MM-DD)"

        try:
            date.fromisoformat(days)
        except ValueError:
            return f"Invalid date format: '{days}'. Please use YYYY-MM-DD"

        added = await self.km_manager.add_single(sender_id, days)
        return (
            f"Added KM entry for {days}"
            if added
            else f"KM entry already exists for {days}"
        )

    async def _handle_addn(self, sender_id: str, days: Optional[str]) -> str:
        if not days or not days.isdigit():
            return "Please specify the number of days to add"
        add_days = int(days)
        await self.km_manager.add_entry(sender_id, add_days)

        start_date = date.today()
        end_date = start_date + timedelta(days=add_days - 1)

        return f"Added {add_days} km days from {start_date} to {end_date}"

    async def _handle_remove(self, sender_id: str, days: Optional[str]) -> str:
        if not days:
            return "Please specify the date to remove (YYYY-MM-DD)"
        removed = await self.km_manager.remove_entry(sender_id, days)
        return (
            f"Removed KM entry for {days}"
            if removed
            else f"No KM entry found for {days}"
        )

    def _get_help_message(self) -> str:
        return """KM Tracker Commands:\n`!km list [days]` - List entries (default 365)\n`!km visualize [days]` - Calendar view (default 365)\n`!km add <YYYY-MM-DD>` - Add single date\n`!km addn <days>` - Add N consecutive days\n`!km remove <YYYY-MM-DD>` - Remove entry\n`!km help` - Show this help"""


# Commands
    @command.new(name="ping")
    async def hello_world(self, evt: MessageEvent) -> None:
        await evt.reply("Pong!")


    @command.new(
        name="km",
        help="km <mode> [arg] - use !km help for details",
        must_consume_args=True,
    )
    @command.argument("mode")
    @command.argument("days", required=False)
    async def add_km(
        self, evt: MessageEvent, mode: str, days: Optional[str] = None
    ) -> None:
        sender_id = evt.sender
        reply = None

        match mode:
            case "help":
                reply = self._get_help_message()
            case "list":
                list_days = self._parse_days_argument(days, 365)
                entries = await self.km_manager.get_entries(sender_id, list_days)
                reply = (
                    await self._build_list_message(sender_id, entries, list_days)
                    if entries
                    else f"No KM entries found for {sender_id}"
                )
            case "visualize":
                reply = await self._handle_visualize(sender_id, days)
            case "add":
                reply = await self._handle_add(sender_id, days)
            case "addn":
                reply = await self._handle_addn(sender_id, days)
            case "remove":
                reply = await self._handle_remove(sender_id, days)
            case _:
                reply = "Unknown mode. Use `!km help` for available commands"

        if reply:
            await evt.reply(reply)
