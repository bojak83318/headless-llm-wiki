import unittest

from src.compile.wrapper import compile_page


class CompileWrapperTests(unittest.TestCase):
    def test_compile_page_pins_deterministic_hyperparameters(self) -> None:
        observed: dict[str, object] = {}

        def fake_generator(**kwargs):
            observed.update(kwargs)
            return "compiled-body"

        result = compile_page(
            content="source-body",
            model_id="example-model-v1",
            prompt_version="prompt-2026-05-13",
            generator=fake_generator,
        )

        self.assertEqual(result.content, "compiled-body")
        self.assertEqual(observed["temperature"], 0.0)
        self.assertEqual(observed["top_p"], 1.0)
        self.assertEqual(observed["top_k"], 1)
        self.assertEqual(observed["presence_penalty"], 0.0)
        self.assertEqual(observed["frequency_penalty"], 0.0)
        self.assertEqual(observed["seed"], 0)
        self.assertTrue(observed["deterministic_kernels"])

    def test_compile_page_includes_reproducibility_envelope_in_run_log(self) -> None:
        result = compile_page(
            content="source-body",
            model_id="example-model-v1",
            prompt_version="prompt-2026-05-13",
        )

        run_log = result.run_log
        self.assertIn("reproducibility_envelope", run_log)
        envelope = run_log["reproducibility_envelope"]

        self.assertIn("driver_version", envelope)
        self.assertIn("cuda_version", envelope)
        self.assertIn("toolchain_version", envelope)
        self.assertIn("environment_digest", envelope)


if __name__ == "__main__":
    unittest.main()
