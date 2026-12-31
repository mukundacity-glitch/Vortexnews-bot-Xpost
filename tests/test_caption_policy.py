import unittest
from caption_policy import validate_caption

def caption_at(length, tags=" #FPL #FantasyPremierLeague #FPLVortex"):
    return "a" * (length - len(tags)) + tags

class CaptionPolicyTest(unittest.TestCase):
    def test_inclusive_bounds(self):
        for count in (270, 275, 280):
            self.assertEqual(validate_caption(caption_at(count)), count)

    def test_reject_length(self):
        for count in (269, 281):
            with self.assertRaises(ValueError):
                validate_caption(caption_at(count))

    def test_tag_counts(self):
        for tags in (" #FPL #FPLVortex", " #FPL #FPLVortex #FPLCommunity #FantasyPremierLeague", " #FPL #fpl #FPLVortex", " #FPLTips #FPLVortex #FantasyPremierLeague"):
            with self.assertRaises(ValueError):
                validate_caption(caption_at(275, tags))

    def test_spaces_and_newlines_count(self):
        value = caption_at(275).replace("a", "\n", 1)
        self.assertEqual(validate_caption(value), 275)

if __name__ == "__main__":
    unittest.main()
