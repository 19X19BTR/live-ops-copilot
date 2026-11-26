"""可选的 LLM 增强接口（默认不启用）。

为什么默认不启用：
1. 客户内网常常没有外网出口，调不了云端模型
2. 规则引擎的结果是可解释、可复现的；LLM 同一份数据两次可能给不同建议，交付验收不好写
3. 引入 SDK 就违背了「零第三方依赖」这条底线

所以这里只定义一个**协议**：如果客户自己有本地模型网关，实现 `explain()` 并注入即可，
其余分析逻辑完全不依赖它。默认 `from_env()` 返回 None，系统走纯规则。
"""
from __future__ import annotations

import os
from typing import Protocol


class LLMAdapter(Protocol):
    """任何实现了 explain() 的对象都能当适配器。"""

    def explain(self, prompt: str) -> str:
        """把一段上下文（指标 + 诊断）交给模型，返回一段人话解释。"""
        ...


class DisabledAdapter:
    """未配置时的占位实现：明确告诉你没开，而不是静默返回空串。"""

    def explain(self, prompt: str) -> str:      # noqa: ARG002
        return "（未配置 LLM，本次只输出规则诊断结果）"


def from_env() -> LLMAdapter | None:
    """按环境变量决定是否启用。默认返回 None（纯规则模式）。

    约定：`LIVEOPS_LLM_GATEWAY` 存在时才认为客户自建了模型网关；
    具体调用方式由客户自己实现适配器后注入 `review.build_review(..., llm=...)`。
    """
    if not os.environ.get("LIVEOPS_LLM_GATEWAY"):
        return None
    return DisabledAdapter()
