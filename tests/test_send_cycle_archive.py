import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from promo_livros.board_store import BoardStore
from promo_livros.campaign_store import CampaignStore
from promo_livros.polls import PollStore
from promo_livros.send_cycle import run_send_cycle
from promo_livros.send_schedule import parse_schedule

ZONE = ZoneInfo("America/Sao_Paulo")


class _Sender:
    def connection_state(self) -> str:
        return "connected"

    def send_jpeg(self, *args, **kwargs):
        raise AssertionError("should not send")


class SendCycleArchiveTests(unittest.TestCase):
    def test_cycle_archives_expired_before_sends(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        db = root / "board.sqlite"
        board = BoardStore(db)
        board.set_sending(False)
        board.save_send_schedule(parse_schedule("08:00", "22:00", "40", "45"))
        polls = PollStore(db)
        campaigns = CampaignStore(db)
        self.addCleanup(board.close)
        self.addCleanup(polls.close)
        self.addCleanup(campaigns.close)
        campaign_id = campaigns.create("Velha")
        campaigns.add_image(campaign_id, "data/campaigns/1/a.jpg")
        campaigns.add_text(campaign_id, "Oi")
        campaigns.set_schedule(campaign_id, None, "2026-11-01")
        config = SimpleNamespace(whatsapp_groups=())
        run_send_cycle(
            config,
            board,
            polls,
            campaigns,
            _Sender(),
            root=root,
            now=datetime(2026, 12, 1, 12, 0, tzinfo=ZONE),
        )
        self.assertIsNotNone(campaigns.campaign(campaign_id).archived_at)