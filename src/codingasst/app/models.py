"""NVIDIA-hosted models, shared by the terminal assistant and the web chat."""

KIMI = "moonshotai/kimi-k3.1-pro"


def _thinking(budget):
    return {"max_tokens": 16384, "reasoning_budget": budget,
            "chat_template_kwargs": {"enable_thinking": True}}


# short name: (label, model ID, request options)
NVIDIA_MODELS = {
    "kimi": ("Kimi K3.1 Pro", KIMI, {"max_tokens": 16384, "seed": 0, "reasoning_effort": "low"}),
    "glm": ("GLM 5.3 Flash", "z-ai/glm-5.3-flash",
            {"max_tokens": 16384, "seed": 0, "temperature": 0.5, "top_p": 1,
             "frequency_penalty": 0, "presence_penalty": 0}),
    "step": ("Step 5 Preview", "stepfun-ai/step-5-preview",
             {"max_tokens": 4096, "temperature": 0.5, "top_p": 1,
              "frequency_penalty": 0, "presence_penalty": 0}),
    "minimax": ("MiniMax M3.1 Flash", "minimaxai/minimax-m3.1-flash",
                {"max_tokens": 16384, "seed": 0, "temperature": 1, "top_p": 0.95}),
    "ultra": ("Nemotron 3 Ultra", "nvidia/nemotron-3-ultra-550b-a55b", _thinking(8192)),
    "laguna": ("Laguna XS 2.1", "poolside/laguna-xs-2.1",
               {"max_tokens": 8192, "temperature": 1, "top_p": 0.95}),
    "lightning": ("Nemotron 3.5 Lightning", "nvidia/nemotron-3.5-lightning-30b-a3b", _thinking(8192)),
}