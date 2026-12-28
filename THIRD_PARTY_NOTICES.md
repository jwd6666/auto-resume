# 第三方开源项目致谢与许可声明

本项目「BOSS 招聘助手（企业端）」部分模块在业务逻辑、页面选择器、平台交互约束与安全护栏设计上参考了以下开源项目。相关借鉴代码均按原许可证要求保留版权与许可声明；如原项目附带额外使用声明，一并在此保留并遵守。

## 1. Snseam / boss-zhipin-mcp

- 项目地址：https://github.com/Snseam/boss-zhipin-mcp
- 许可证：MIT License（Copyright (c) 2026 boss-zhipin-mcp contributors）
- 参考范围：推荐/搜索候选人卡片 expectId 唯一定位、候选人弹窗 `data-expectid` 身份核对（`_candidate_dialog`）、先检查收藏/已沟通状态再决定动作、「点击不等于送达」的结果确认原则与选择器细节（主要对应 `backend/app/services/recruiter/boss_hr_actions.py`、`boss_hr_collector.py`、`boss_hr_pages.py`）。

```
MIT License

Copyright (c) 2026 boss-zhipin-mcp contributors

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

## 2. can4hou6joeng4 / boss-agent-cli

- 项目地址：https://github.com/can4hou6joeng4/boss-agent-cli
- 许可证：MIT License（Copyright (c) 2026 can4hou6joeng4）
- 参考范围：招聘端只读接口参数结构（在招职位列表、搜索牛人查询参数）、接口签名与 WebSocket+Protobuf 发送机制的逆向实证结论、只读接口异常与错误码语义（对应 `boss_hr_pages.py`、`boss_hr_collector.py`）。

```
MIT License

Copyright (c) 2026 can4hou6joeng4

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

## 3. drydraft / boss-recruit-kit

- 项目地址：https://github.com/drydraft/boss-recruit-kit
- 许可证：MIT License + 原仓库附加「使用声明」（GitHub 标为 NOASSERTION）
- 参考范围：G1–G6 粗筛门槛与留言软例外、无原文证据维度记 0 与逐字原文核验、后置确定性扣分、三级简历读取顺序与 Canvas `300×150` 节流占位识别、聊天列表约 40 行限制与搜索下拉建议、求简历两步确认及系统消息文案/`aid=37` 证据、招呼间隔与安全冷却节奏（对应 `screener.py`、`boss_hr_resume.py`、`boss_hr_collector.py`、`boss_hr_actions.py`、`boss_hr_automator.py`）。

```
MIT License

Copyright (c) 2025 boss-recruit-kit contributors

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.

---

## 使用声明（重要）

本软件提供的是**面向招聘方在自己账号内操作 BOSS 直聘（zhipin.com）页面的效率工具**。

- 使用者应当遵守所在地区法律法规以及平台的服务条款与社区规范；
- 请勿用于批量骚扰、爬取他人隐私数据、绕过平台正常风控、或任何未经授权的用途；
- 请控制操作频率（参考 `docs/OPERATIONS.md` 的节奏建议），避免对平台造成不合理负担；
- 候选人简历等个人信息属于敏感数据，请仅在你的招聘流程内使用并妥善保管，不要外传；
- 使用本软件产生的一切后果由使用者自行承担。
```

## 4. bytedance / agentkit-samples

- 项目地址：https://github.com/bytedance/agentkit-samples
- 许可证：Apache License 2.0
- 参考范围：技能文档中描述的 JD 显性+隐性要求拆解思路、研发/AI/职能岗位权重预设模板、Must 一票否决 + 1–5 星分层思路（代码为本项目重新实现，未直接复制原仓库 Python 代码；Apache-2.0 全文遵循原仓库）。

## 5. 未复制代码项目声明（GPL-3.0 / 非商业限制）

- `hughYieh/zhaopin-boss-chrome`（GPL-3.0，README 注明请勿用于商业用途）：仅在调研阶段理解筛选维度的业务概念，**未复制其任何源代码、HTML/JS/CSS 或提示词文本**，避免 GPL 传染性及非商业条款冲突。
- `byted-samples` 中 `goodhr`（Apache-2.0）：仅作流程思路参考，未直接复制其代码。
