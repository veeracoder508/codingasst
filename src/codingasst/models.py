"""NVIDIA-hosted models offered by both the terminal and the web page."""
KIMI = "moonshotai/kimi-k3.1-pro"
THINK = {"chat_template_kwargs": {"enable_thinking": True}}

# short name: (label, model ID, extra request settings)
NVIDIA_MODELS = {
    "kimi": ("Kimi K3.1 Pro", KIMI, {"seed": 0, "reasoning_effort": "low"}),
    "glm": ("GLM 5.3 Flash", "z-ai/glm-5.3-flash", {}),
    "step": ("Step 5 Preview", "stepfun-ai/step-5-preview", {}),
    "minimax": ("MiniMax M3.1 Flash", "minimaxai/minimax-m3.1-flash", {"reasoning_effort": "low"}),
    "ultra": ("Nemotron 3 Ultra 550B", "nvidia/nemotron-3-ultra-550b-a55b", THINK),
    "laguna": ("Laguna XS 2.1", "poolside/laguna-xs-2.1", {}),
    "lightning": ("Nemotron 3.5 Lightning", "nvidia/nemotron-3.5-lightning-30b-a3b", THINK),
}
OPTIONS = {model: {"max_tokens": 16384, **extra} for _, model, extra in NVIDIA_MODELS.values()}
