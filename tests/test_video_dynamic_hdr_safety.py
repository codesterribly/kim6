"""Dynamic HDR preservation disclosure regression tests."""

import unittest

from kim_video_convert import dynamic_hdr_warning


class DynamicHdrSafetyTests(unittest.TestCase):
    def test_dolby_vision_profiles_warn(self):
        for profile in (5, 8):
            with self.subTest(profile=profile):
                warning = dynamic_hdr_warning({
                    "side_data_list": [{
                        "side_data_type": "DOVI configuration record",
                        "dv_profile": profile,
                    }],
                })
                self.assertIn(
                    f"Dolby Vision Profile {profile}", warning
                )
                self.assertIn("will not be preserved", warning)

    def test_profile_5_color_limitation(self):
        warning = dynamic_hdr_warning({
            "side_data_list": [{
                "side_data_type": "DOVI configuration record",
                "dv_profile": 5,
            }],
        })
        self.assertIn("color representation", warning)

    def test_dolby_vision_codec_tag(self):
        self.assertIn(
            "Dolby Vision",
            dynamic_hdr_warning({"codec_tag_string": "dvh1"}),
        )

    def test_hdr10plus_disclosure(self):
        warning = dynamic_hdr_warning({
            "side_data_list": [{
                "side_data_type":
                    "HDR Dynamic Metadata SMPTE2094-40 (HDR10+)",
            }],
        })
        self.assertIn("HDR10+", warning)
        self.assertIn("will not be preserved", warning)

    def test_unverified_dynamic_metadata(self):
        for transfer in ("smpte2084", "arib-std-b67"):
            with self.subTest(transfer=transfer):
                warning = dynamic_hdr_warning({
                    "color_transfer": transfer,
                })
                self.assertIn("if present", warning)
                self.assertIn("not been verified", warning)

    def test_sdr_with_orphaned_cll(self):
        self.assertEqual(
            dynamic_hdr_warning({
                "color_transfer": "bt709",
                "side_data_list": [{
                    "side_data_type": "Content light level metadata",
                    "max_content": 1100,
                    "max_average": 180,
                }],
            }),
            "",
        )


if __name__ == "__main__":
    unittest.main()
