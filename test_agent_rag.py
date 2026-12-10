"""Tests for SimpleRulesRAG, BookingAgent, and FastAPI web endpoints."""
import unittest

from fastapi.testclient import TestClient

from agent import BookingAgent
from app import app
from main import TABLES
from rag import SimpleRulesRAG
from service import BookingService


class RagRetrievalTests(unittest.TestCase):
    def setUp(self):
        self.rag = SimpleRulesRAG()

    def test_loads_all_rules_from_markdown(self):
        ids = {c.id for c in self.rag.chunks}
        for expected in ("RESTAURANT", "R1", "R2", "R3", "R4", "R5", "R6", "R7", "R8", "R5-relaxed", "R9", "R10"):
            self.assertIn(expected, ids)

    def test_retrieves_r5_for_couple_on_big_table(self):
        hits = self.rag.retrieve("Why can't a couple take the 8-top?")
        self.assertTrue(hits)
        self.assertEqual(hits[0].chunk.id, "R5")

    def test_retrieves_r2_for_last_seating(self):
        hits = self.rag.retrieve("What are the opening hours and last seating?")
        self.assertIn("R2", [h.chunk.id for h in hits])

    def test_out_of_scope_query_returns_no_hallucinated_match(self):
        hits = self.rag.retrieve("Do you serve gluten-free pasta or sushi?", min_score=0.10)
        self.assertEqual(hits, [])


class BookingAgentTests(unittest.TestCase):
    def setUp(self):
        self.svc = BookingService(TABLES)
        self.agent = BookingAgent(self.svc)

    def test_natural_language_booking_with_pm_time(self):
        resp = self.agent.handle("Book a table for 4 for Maya at 7pm")
        self.assertEqual(resp.intent, "book_table")
        self.assertEqual(resp.decisions[0]["kind"], "confirmed")
        self.assertEqual(resp.decisions[0]["booking"]["table_id"], "T3")
        self.assertEqual(resp.decisions[0]["booking"]["start"], "19:00")
        self.assertTrue(any(c["id"] == "R6" for c in resp.rag_chunks))

    def test_multi_turn_slot_filling(self):
        r1 = self.agent.handle("I want to book a table for 2 at 7:30pm", session_id="s1")
        self.assertEqual(r1.intent, "slot_filling")
        r2 = self.agent.handle("Elena", session_id="s1")
        self.assertEqual(r2.intent, "book_table")
        self.assertEqual(r2.decisions[0]["kind"], "confirmed")
        self.assertEqual(r2.decisions[0]["booking"]["name"], "Elena")
        self.assertEqual(r2.decisions[0]["booking"]["start"], "19:30")

    def test_policy_qa_grounded_in_rag(self):
        resp = self.agent.handle("Why can't a couple take the 8-top?")
        self.assertEqual(resp.intent, "policy_qa")
        self.assertIn("R5", resp.reply)
        self.assertIn("2 empty seats", resp.reply)

    def test_anti_hallucination_on_unknown_topic(self):
        resp = self.agent.handle("Do you serve gluten-free pasta?")
        self.assertEqual(resp.intent, "out_of_scope")
        self.assertEqual(resp.rag_chunks, [])
        self.assertIn("RULES.md", resp.reply)

    def test_block_table_reseats_or_flags(self):
        self.agent.handle("Book 4 for Ben at 19:00")
        self.agent.handle("Book 4 for Cho at 19:00")
        self.agent.handle("Book 6 for Dev at 19:00")
        resp = self.agent.handle("Block T3 from 17:00 to 22:00 because broken leg")
        self.assertEqual(resp.intent, "block_table")
        self.assertEqual(len(resp.decisions), 1)
        self.assertEqual(resp.decisions[0]["kind"], "moved")
        self.assertEqual(resp.decisions[0]["booking"]["table_id"], "T6")


class WebAppTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)
        self.client.post("/api/reset")

    def test_serves_html_homepage(self):
        res = self.client.get("/")
        self.assertEqual(res.status_code, 200)
        self.assertIn("TableMind", res.text)

    def test_chat_book_block_and_rebook_flow(self):
        res = self.client.post("/api/scenario/demo", json={"include_disruptions": True})
        self.assertEqual(res.status_code, 200)
        state = res.json()["state"]
        self.assertEqual(state["stats"]["needs_rebooking"], 1)
        flagged = next(b for b in state["bookings"] if b["status"] == "needs_rebooking")

        rebook_res = self.client.post("/api/rebook", json={"booking_id": flagged["id"], "time": "17:30"})
        self.assertEqual(rebook_res.status_code, 200)
        self.assertEqual(rebook_res.json()["decision"]["kind"], "moved")
        self.assertEqual(rebook_res.json()["state"]["stats"]["needs_rebooking"], 0)

    def test_rag_search_endpoint(self):
        res = self.client.get("/api/rag/search", params={"q": "private party blocked"})
        self.assertEqual(res.status_code, 200)
        ids = [r["id"] for r in res.json()["results"]]
        self.assertIn("R8", ids)


if __name__ == "__main__":
    unittest.main(verbosity=2)
