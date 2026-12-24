def chat_options(config, model_key, *, timeout, max_tokens):
    options = {"model": config[model_key], "api_key": config["CHAT_MODEL_API_KEY"],
               "timeout": timeout, "max_retries": 0, "max_tokens": max_tokens}
    if config.get("CHAT_MODEL_BASE_URL"):
        options["base_url"] = config["CHAT_MODEL_BASE_URL"]
    thinking = (config.get("CHAT_MODEL_THINKING") or "").strip().lower()
    if thinking:
        if thinking not in {"enabled", "disabled"}:
            raise ValueError("CHAT_MODEL_THINKING must be enabled or disabled")
        options["extra_body"] = {"thinking": {"type": thinking}}
    from .model_usage import UsageHandler
    options["callbacks"] = [UsageHandler(config, model_key)]
    return options
