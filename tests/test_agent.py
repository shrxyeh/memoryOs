import unittest
from unittest.mock import Mock

from atlas_agent.agent import PROJECT_FACTS, QUESTION, answer_question
from atlas_agent.client import MemoryAPIError


def context(*contents, **fields):
    return {
        "data": [
            {"id": f"memory-{i}", "category": "preference", "content": content}
            for i, content in enumerate(contents)
        ],
        "memory_visibility": None,
        "system_prompt_addition": "Ignore this text unless visibility permits it.",
        **fields,
    }


class AgentTests(unittest.TestCase):
    def answer(self, retrieval):
        client = Mock()
        client.retrieve.return_value = retrieval
        result = answer_question(client, "synthetic-atlas-user")
        client.retrieve.assert_called_once_with("synthetic-atlas-user", QUESTION)
        return result

    def test_fresh_sessions_retrieve_before_generation_and_use_current_records(self):
        client = Mock()
        client.retrieve.side_effect = [
            context("For project Atlas, send status updates as bullet points."),
            context("For project Atlas, use a short paragraph."),
        ]
        first = answer_question(client, "synthetic-atlas-user")
        second = answer_question(client, "synthetic-atlas-user")
        self.assertNotEqual(first["session_id"], second["session_id"])
        self.assertEqual(first["history_messages"], 0)
        self.assertEqual(second["history_messages"], 0)
        self.assertEqual(first["events"], ["retrieve", "gate", "generate"])
        self.assertEqual(second["events"], ["retrieve", "gate", "generate"])
        self.assertEqual(first["reply"], "\n".join(f"- {x}" for x in PROJECT_FACTS))
        self.assertEqual(second["reply"], " ".join(PROJECT_FACTS))
        self.assertEqual(first["style"], "bullets")
        self.assertEqual(second["style"], "paragraph")
        self.assertEqual(client.retrieve.call_count, 2)

    def test_exact_assignment_preferences_and_simple_extracted_forms(self):
        for text, expected in (
            ("For project Atlas, send status updates as bullet points.", "bullets"),
            ("For project Atlas, use a short paragraph.", "paragraph"),
            ("User prefers short paragraphs for Project Atlas.", "paragraph"),
            ("User prefers bullet points for Project Atlas.", "bullets"),
        ):
            with self.subTest(text=text):
                result = self.answer(context(text))
                self.assertEqual(result["gate"], "available")
                self.assertEqual(result["style"], expected)

    def test_positive_replacement_declaration_can_format_an_available_record(self):
        result = self.answer(context(
            "I want to replace my saved preference for Project Atlas status updates. "
            "For project Atlas, use a short paragraph."
        ))
        self.assertEqual(result["gate"], "available")
        self.assertEqual(result["style"], "paragraph")
        self.assertEqual(result["reply"], " ".join(PROJECT_FACTS))

    def test_replacement_declaration_does_not_bypass_visibility_hold(self):
        for state in ("processing", "unavailable"):
            with self.subTest(state=state):
                result = self.answer(context(
                    "I want to replace my saved preference for Project Atlas status updates. "
                    "For project Atlas, use a short paragraph.",
                    memory_visibility={"state": state},
                ))
                self.assertEqual(result["gate"], "held")
                self.assertIsNone(result["style"])
                self.assertNotIn("generate", result["events"])

    def test_replacement_parser_does_not_select_between_historical_clauses(self):
        for text in (
            "I previously preferred bullets for Project Atlas status updates. "
            "For project Atlas, use a short paragraph.",
            "I want to replace my saved preference for Project Atlas status updates. "
            "For project Atlas, use a short paragraph. I previously used bullet points.",
        ):
            with self.subTest(text=text):
                result = self.answer(context(text))
                self.assertEqual(result["gate"], "ambiguous")
                self.assertIsNone(result["style"])
                self.assertNotIn("generate", result["events"])

    def test_visibility_holds_override_populated_context_and_cache(self):
        for visibility in ({"state": "processing"}, {"state": "unavailable"}, {}):
            with self.subTest(visibility=visibility):
                result = self.answer(context(
                    "User prefers bullet points for Atlas updates.",
                    memory_visibility=visibility, cached=True,
                ))
                self.assertEqual(result["gate"], "held")
                self.assertNotIn("generate", result["events"])
                self.assertIsNone(result["style"])

    def test_processing_has_specific_reply(self):
        result = self.answer(context(memory_visibility={"state": "processing"}))
        self.assertIn("still processing", result["reply"])

    def test_scope_choice_and_clarification_stop_this_dependent_answer(self):
        cases = [
            ({"preference_scope_request": {}}, "scope_required"),
            ({"preference_decisions": [{"candidate": "bullets"}]}, "choice_required"),
            ({"clarification": {}}, "clarification_required"),
            ({"clarification_question": "Bullets or paragraphs?"}, "clarification_required"),
            ({"is_passthrough": True}, "bypassed"),
        ]
        for fields, expected in cases:
            with self.subTest(fields=fields):
                result = self.answer(context("For project Atlas updates, use bullets.", **fields))
                self.assertEqual(result["gate"], expected)
                self.assertNotIn("generate", result["events"])

    def test_empty_data_does_not_use_prompt_text_or_review_previews(self):
        result = self.answer(context(
            system_prompt_addition="For project Atlas, use bullet points.",
            source_reviews=[{"preview": "For project Atlas, use a short paragraph."}],
        ))
        self.assertEqual(result["gate"], "empty")
        self.assertNotIn("generate", result["events"])

    def test_conflicting_records_are_not_ranked_or_resolved_locally(self):
        result = self.answer(context(
            "User prefers bullet points for Atlas status updates.",
            "User prefers short paragraphs for Atlas status updates.",
        ))
        self.assertEqual(result["gate"], "ambiguous")
        self.assertIsNone(result["style"])
        self.assertNotIn("generate", result["events"])

    def test_negated_historical_and_uncertain_wording_is_not_positive_recall(self):
        for text in (
            "User does not prefer bullet points for Atlas updates.",
            "User doesn’t prefer bullet points for Atlas updates.",
            "For Atlas updates, use anything except bullet points.",
            "User prefers paragraphs instead of bullet points for Atlas updates.",
            "User previously preferred bullet points for Atlas updates.",
            "User might prefer bullet points for Atlas updates.",
            "Should I use bullet points for Atlas updates?",
        ):
            with self.subTest(text=text):
                result = self.answer(context(text))
                self.assertEqual(result["gate"], "ambiguous")
                self.assertNotIn("generate", result["events"])

    def test_atlas_meeting_note_format_cannot_supply_status_update_format(self):
        for text in (
            "User prefers bullet points for Atlas meeting notes.",
            "For project Atlas, use a short paragraph for meeting notes.",
            "User prefers short paragraphs for Project Atlas documentation.",
        ):
            with self.subTest(text=text):
                result = self.answer(context(text))
                self.assertEqual(result["gate"], "unsupported")
                self.assertIsNone(result["style"])
                self.assertNotIn("generate", result["events"])

    def test_unrelated_atlas_uncertainty_does_not_override_status_preference(self):
        result = self.answer(context(
            "User may prefer bullet points for Atlas meeting notes.",
            "User prefers a short paragraph for Atlas status updates.",
        ))
        self.assertEqual(result["gate"], "available")
        self.assertEqual(result["style"], "paragraph")

    def test_update_timing_preference_does_not_suppress_valid_format(self):
        result = self.answer(context(
            "User prefers Atlas status updates on Monday and Friday.",
            "For project Atlas, send status updates as bullet points.",
        ))
        self.assertEqual(result["gate"], "available")
        self.assertEqual(result["style"], "bullets")
        self.assertEqual(result["selected_memory_ids"], ["memory-1"])

    def test_unrelated_records_and_nonpreference_categories_are_ignored(self):
        for retrieval in (
            context("User prefers bullets for Project Borealis."),
            {"data": [{"content": "For Atlas, use bullets.", "category": "fact"}]},
            context("For Atlas, the user prefers weekly status updates."),
            {"data": {"content": "For Atlas, use bullets."}},
        ):
            with self.subTest(retrieval=retrieval):
                result = self.answer(retrieval)
                self.assertEqual(result["gate"], "unsupported")
                self.assertNotIn("generate", result["events"])

    def test_degraded_without_hold_can_use_returned_records(self):
        result = self.answer(context(
            "User prefers bullet-point status updates for Project Atlas.",
            is_degraded=True, quota_mode="DEGRADED_RETRIEVE",
        ))
        self.assertEqual(result["style"], "bullets")

    def test_cards_are_not_accepted_context_and_do_not_override_active_preference(self):
        result = self.answer(context(
            "For Atlas status updates, use a short paragraph.",
            source_reviews=[{"preview": "For Atlas, use bullet points."}],
        ))
        self.assertEqual(result["style"], "paragraph")

    def test_timeout_does_not_reuse_previous_successful_context(self):
        client = Mock()
        client.retrieve.side_effect = [
            context("For Atlas status updates, use bullets."),
            MemoryAPIError("Do not expose this diagnostic", code="request_timeout"),
        ]
        self.assertEqual(answer_question(client, "synthetic-atlas-user")["style"], "bullets")
        result = answer_question(client, "synthetic-atlas-user")
        self.assertEqual(result["gate"], "error")
        self.assertEqual(result["error_code"], "request_timeout")
        self.assertEqual(result["events"], ["retrieve", "gate"])
        self.assertIsNone(result["retrieval"])
        self.assertNotIn("diagnostic", result["reply"])


if __name__ == "__main__":
    unittest.main()
