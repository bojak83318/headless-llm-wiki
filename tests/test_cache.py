import tempfile
import unittest

from src.compile.cache import CompileCache


class CompileCacheTests(unittest.TestCase):
    def test_make_key_uses_required_tuple_fields(self) -> None:
        key_a = CompileCache.make_key(
            input_hash="abc",
            model_id="model-x",
            prompt_version="prompt-v1",
            compiler_version="compiler-v1",
        )
        key_b = CompileCache.make_key(
            input_hash="abc",
            model_id="model-x",
            prompt_version="prompt-v1",
            compiler_version="compiler-v1",
        )
        key_c = CompileCache.make_key(
            input_hash="abc",
            model_id="model-y",
            prompt_version="prompt-v1",
            compiler_version="compiler-v1",
        )

        self.assertEqual(key_a, key_b)
        self.assertNotEqual(key_a, key_c)

    def test_file_cache_round_trip(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            cache = CompileCache(tmpdir)
            key = CompileCache.make_key("in", "m", "p", "c")

            self.assertIsNone(cache.get(key))

            payload = b"compiled-output-bytes"
            cache.set(key, payload)

            self.assertEqual(cache.get(key), payload)


if __name__ == "__main__":
    unittest.main()
