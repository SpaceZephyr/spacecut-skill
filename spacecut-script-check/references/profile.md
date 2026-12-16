# profile.json 说明

路径：默认 `~/.spacecut-skills/profile.json`。可以用 `--profile` 指到别处，或者用 `--data-dir`、`SPACECUT_SKILLS_HOME` 换数据目录。

profile 是你自己的信息，不是规则。填了之后相关规则才会检查，没填的规则会自动跳过，并在报告的「没有检查的规则」里说明原因。

## 字段

| 字段 | 类型 | 作用 |
|---|---|---|
| `brands` | 字符串数组 | 自家品牌名。用于「禁止外链平台的品牌提醒」和「普通提到自家品牌」的白名单 |
| `domains` | 字符串数组 | 自家域名，同上 |
| `paid_tiers` | 字符串数组 | 付费档位名，例如专业版、Pro |
| `whitelist` | 字符串数组 | 你确认可以正常露出的产品名，会并进模型名白名单 |
| `blocked_platforms` | 字符串数组 | 你声明禁止外链的平台，填了才会检查品牌提醒 |
| `platform_text_verified` | 字符串数组 | 你逐条核对过规则原文的平台。这些平台上平台类规则的置信度上限从 50 升到 85 |
| `own_data_verified` | 布尔 | 你用自己的账号数据核对过观察类规则。为真时观察和启发类规则的上限从 50 升到 70 |
| `baselines` | 对象 | 覆盖密度基线，例如 `{"ops": {"per_min": 3.0}}` |

平台 ID 统一用：`xiaohongshu`、`douyin`、`bilibili`、`wechat-channels`。

## 例子

```json
{
  "schema_version": "1.0",
  "brands": ["SpaceCut"],
  "domains": ["spacecut.art"],
  "paid_tiers": ["Pro"],
  "whitelist": [],
  "blocked_platforms": ["xiaohongshu"],
  "platform_text_verified": [],
  "own_data_verified": false,
  "baselines": {
    "ops": { "per_min": 3.0 }
  }
}
```

## 填写建议

- `platform_text_verified` 只填你真的核对过原文的平台。填了会把置信度上限抬到 85，报告里会写「平台原文已核对」。没核对就别填，50 的上限是提醒你这条依据不够硬。
- `own_data_verified` 同理，只有你拿自己的账号数据验证过观察类规则才填。
- `blocked_platforms` 填了之后，在这些平台上提到品牌、域名或付费档位会出警告；在其他平台上只算白名单。
- 不要在 profile 里写密码、cookie、令牌。这个文件只放公开的品牌和平台信息。
