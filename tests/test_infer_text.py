"""Adapter text handling without installing Torch in the app environment."""

import unittest
from unittest.mock import Mock

from scripts.training.infer import decode_answer


class InferTextTest(unittest.TestCase):
    def test_preserves_indentation_and_line_endings(self):
        text = "    if ready:\r\n        return 1  \r\n"
        tokenizer = Mock(eos_token_id=99)
        tokenizer.decode.return_value = text
        for limit, eos in ((4, None), (3, None), (3, 99), (3, [98, 99])):
            self.assertEqual(decode_answer(tokenizer, [1, 2, 99], limit, eos), text)
        tokenizer.decode.assert_called_with([1, 2, 99], skip_special_tokens=True)

    def test_no_eos_at_limit_marks_partial_result(self):
        tokenizer = Mock(eos_token_id=None)
        tokenizer.decode.return_value = "응답"
        for eos in ([98, 99], 99, None):
            with self.subTest(eos=eos):
                self.assertEqual(decode_answer(tokenizer, [1, 2], 2, eos),
                                 "응답\n\n[답변 길이 제한에 도달했습니다. 이어서 질문해 주세요.]")

    def test_blank_generation_is_an_error(self):
        tokenizer = Mock(eos_token_id=99)
        tokenizer.decode.return_value = " \n\t"
        with self.assertRaisesRegex(ValueError, "빈 답변"):
            decode_answer(tokenizer, [1, 2], 2, 99)
