
from .LLMEnums import LLMEnums
from .Provider import OpenAIProvider, CoHereProvider, GeminiProvider

class LLMProviderFactory:
    def __init__(self, config: dict):
        self.config = config

    def create(self, provider: str):
        if not getattr(self.config, f"{provider}_API_KEY", None):
            return None

        if provider in (LLMEnums.OPENAI.value, LLMEnums.OPENROUTER.value):
            router = provider == LLMEnums.OPENROUTER.value
            return OpenAIProvider(
                api_key = self.config.OPENROUTER_API_KEY if router else self.config.OPENAI_API_KEY,
                base_url = "https://openrouter.ai/api/v1" if router else self.config.OPENAI_API_URL,
                default_input_max_characters=self.config.INPUT_DAFAULT_MAX_CHARACTERS,
                default_generation_max_output_tokens=self.config.GENERATION_DAFAULT_MAX_TOKENS,
                default_generation_temperature=self.config.GENERATION_DAFAULT_TEMPERATURE
            )

        if provider == LLMEnums.COHERE.value:
            return CoHereProvider(
                api_key = self.config.COHERE_API_KEY,
                default_input_max_characters=self.config.INPUT_DAFAULT_MAX_CHARACTERS,
                default_generation_max_output_tokens=self.config.GENERATION_DAFAULT_MAX_TOKENS,
                default_generation_temperature=self.config.GENERATION_DAFAULT_TEMPERATURE
            )

        if provider == LLMEnums.GEMINI.value:
            return GeminiProvider(
                api_key = self.config.GEMINI_API_KEY,
                default_input_max_characters=self.config.INPUT_DAFAULT_MAX_CHARACTERS,
                default_generation_max_output_tokens=self.config.GENERATION_DAFAULT_MAX_TOKENS,
                default_generation_temperature=self.config.GENERATION_DAFAULT_TEMPERATURE
            )

        return None
