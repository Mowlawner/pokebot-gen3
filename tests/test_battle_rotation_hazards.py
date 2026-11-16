import unittest

from modules.battle_rotation_hazards import swap_out_hazards, trapping_ability_applies


class SwapOutHazardTests(unittest.TestCase):
    def test_pursuit_blocks_by_rom_effect(self):
        hazards = swap_out_hazards(["Pursuit", "Tackle"])
        self.assertEqual(hazards.pursuit, ("Pursuit",))
        self.assertTrue(hazards.blocks_swap_out)

    def test_plain_moves_do_not_block(self):
        hazards = swap_out_hazards(["Tackle", "Growl"], foe_ability="Intimidate")
        self.assertFalse(hazards.blocks_swap_out)
        self.assertIsNone(hazards.describe())

    def test_trapping_moves_only_matter_for_a_delayed_swap(self):
        self.assertFalse(swap_out_hazards(["Mean Look"], swap_is_first_action=True).blocks_swap_out)
        delayed = swap_out_hazards(["Mean Look", "Wrap", "Ingrain"], swap_is_first_action=False)
        self.assertEqual(delayed.trapping_moves, ("Ingrain", "Mean Look", "Wrap"))
        self.assertTrue(delayed.blocks_swap_out)

    def test_unknown_moves_are_a_hazard(self):
        hazards = swap_out_hazards([], moves_complete=False)
        self.assertTrue(hazards.unknown_moves)
        self.assertTrue(hazards.blocks_swap_out)

    def test_trapping_abilities_depend_on_the_leaving_pokemon(self):
        self.assertEqual(trapping_ability_applies("Shadow Tag", ["Water"], "Torrent"), "Shadow Tag")
        self.assertEqual(trapping_ability_applies("Arena Trap", ["Water"], "Torrent"), "Arena Trap")
        self.assertIsNone(trapping_ability_applies("Arena Trap", ["Flying", "Normal"], "Keen Eye"))
        self.assertIsNone(trapping_ability_applies("Arena Trap", ["Psychic"], "Levitate"))
        self.assertEqual(trapping_ability_applies("Magnet Pull", ["Steel", "Rock"], "Sturdy"), "Magnet Pull")
        self.assertIsNone(trapping_ability_applies("Magnet Pull", ["Water"], "Torrent"))

    def test_existing_trap_blocks(self):
        self.assertTrue(swap_out_hazards(["Tackle"], already_trapped=True).blocks_swap_out)

    def test_custom_effect_lookup_is_used(self):
        hazards = swap_out_hazards(["Mystery"], effect_of=lambda name: "PURSUIT")
        self.assertEqual(hazards.pursuit, ("Mystery",))


if __name__ == "__main__":
    unittest.main()
