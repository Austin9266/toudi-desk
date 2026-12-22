# 投递台

一个在自己 Mac 上运行的求职工具：找岗位、管岗位、帮你填网申、提醒笔面试。**所有资料都在你自己的电脑上，最后的“提交”永远由你自己点。**

个人项目，免费公开，不盈利，不保证维护。

![岗位库](docs/images/library.png)

<sub>截图里的单位和人物都是虚构的。</sub>

## 它能做什么

| 页面 | 做什么 |
|---|---|
| 岗位库 | 所有岗位放一张表里。按截止时间、城市、行业筛选；星标表示想不想投，闪电表示急不急；不合适的移到“已清退”，随时能恢复 |
| AI 找工作 | 按你的简历生成求职方向，联网搜新岗位、去重、打分，你挑好再导入。还能翻你指定的高校就业网 |
| 网申助手 | 打开专用浏览器，读网申页面，按你的简历一项项填，拿不准的会停下来问你。可以单独填一份，也可以最多 5 份同时填，每份都能单独暂停、停止、插话 |
| 我的简历 | 一份主简历，可以让 AI 从你粘贴的内容整理出来，也能看“脱敏后的样子” |
| 招聘信息识别 | 粘贴公告、群消息、链接或图片，拆成岗位草稿，确认后入库 |
| 笔面试日历 | 粘贴笔试、面试通知，识别时间，确认后写进 iCloud 日历 |

![AI 找工作](docs/images/finder.png)

![网申助手](docs/images/batch.png)

### 它不会做什么

- 不点“提交”“投递”“发送”，不勾同意协议。
- 不代过验证码、不代登录、不替你上传附件。
- 不读你的邮箱。
- 不保证填得都对。**提交前请从头到尾检查一遍**，投递后果由你自己负责。

## 要准备什么

1. **一台 Mac。** 只在 macOS 上考虑过，其他系统见[文末](#不是-mac)。
2. **Python 3.8 以上。** 没有的话，打开“终端”，粘贴下面这行并回车，按提示装好（它同时装好读图和日历要用的编译工具）：

   ```bash
   xcode-select --install
   ```

3. **Google Chrome。** 网申助手和免费搜索要用。
4. **一把 AI 的 API Key。** 见下一节，这是唯一要花钱的东西。

不用装任何 Python 包。

## 要买什么

**只要买一样：下面任意一家的“标准 API”，按用量付费。** 充一点余额，新建一个 API Key，粘贴到“AI 设置”就能跑。联网搜索默认用免费的浏览器搜索，不用另外买。

![AI 设置](docs/images/ai-settings.png)

| 服务商 | 去哪里建 Key | 说明 |
|---|---|---|
| 智谱 GLM | [open.bigmodel.cn](https://open.bigmodel.cn/usercenter/apikeys) | 国内直连，默认模型便宜，能看图 |
| Kimi | [platform.kimi.com](https://platform.kimi.com/console/api-keys) | 国内直连，最低充 10 元 |
| DeepSeek | [platform.deepseek.com](https://platform.deepseek.com/api_keys) | 国内直连，工作日 9–12 点、14–18 点价格翻倍 |
| OpenAI | [platform.openai.com](https://platform.openai.com/api-keys) | 先确认你所在的地区能用 |
| Anthropic Claude | [platform.claude.com](https://platform.claude.com/settings/keys) | 先确认你所在的地区能用 |
| 自定义接口 | 你自己的服务商 | 中转站、网关、本机模型。地址、协议、鉴权、请求头、额外参数都能填 |

不知道选哪家：在国内就从智谱、Kimi、DeepSeek 里挑一家，用默认模型。

### 容易买错的地方

- **聊天会员不能当 API 用。** ChatGPT Plus、Claude Pro、Kimi 会员和 API 是分开收费的。
- **编码套餐有风险。** 设置里有智谱 GLM Coding 和 Kimi Code 套餐的选项，但**两家官方都写明，套餐不能用在自己搭的程序里**，自建应用要走标准 API。用套餐可能被拒绝、限速，甚至停用。程序如实标明自己的身份，不会伪装成别的工具。拿不准就选标准 API。
- **智谱的联网搜索单独扣现金。** 资源包和套餐都不抵扣。默认的免费搜索不受影响。
- **DeepSeek、智谱搜索是可选的。** 觉得免费搜索慢或者不准，再到“AI 找工作”最下面的设置里换，大约每次 0.005 到 0.05 元。

模型想分开用也可以：一个负责看图，一个负责处理文字。只有一个能看图的模型也够用。

<details>
<summary>两个和模型有关的细节</summary>

- 使用 Claude 时，请求默认带上官方的 `fallbacks: "default"`：模型因为安全规则拒答时，由官方换一个模型接着答。
- Claude Opus 5.6 要求账户允许保留数据 30 天。开了“零数据保留”的组织请换别的模型。

</details>

以上信息核对于 2026 年 12 月 22 日，价格和规则以官网为准。

## 怎么启动

1. 点本页右上角的 **Code → Download ZIP**，解压到一个固定的位置。
2. 双击 `start_mac.command`。
   - 提示“无法打开”时：打开“系统设置 → 隐私与安全性”，往下找到它，点“仍要打开”。
   - 或者在“终端”里进入这个文件夹，运行 `python3 -B app/server.py`。
3. 浏览器会打开 `http://127.0.0.1:8765`。首页会一步步带你做完：填 AI Key、写简历、定求职方向。
4. 关掉那个终端窗口就是退出。

更新版本时，把旧文件夹里的 `data/` 搬到新文件夹里。**`data/` 是你的全部个人资料，请自己备份。**

## 高校就业网怎么选

在“AI 找工作”里可以填几个高校就业网，程序会去翻招聘公告。选得准比选得多有用：

1. **先填自己学校的。** 单位去那里发公告，就是想招你们学校的人。
2. **再填目标城市里、和你专业对口的学校。** 想去杭州做产品，就找杭州的综合类或理工类学校。
3. **要填就业网，不是学校官网。** 搜“学校名 + 就业网”，域名多半长这样：`job.学校.edu.cn`、`career.学校.edu.cn`、`jy.学校.edu.cn`，也有学校用 `91job.org.cn` 之类的平台。
4. **先自己打开看一眼。** 不登录就能看到招聘公告列表、最近还在更新的才有用。最好直接填列表页的网址。
5. **先加两三个。** 每多一个都会更慢，也更费 AI 用量。

## 隐私

- 证件号、手机号、邮箱、住址等默认换成占位符再发给 AI，真实内容只在你的电脑上填进网页。
- **姓名、学校、经历会发给你选的那家 AI**，填表要用到。
- “招聘信息识别”和“笔面试日历”里你粘贴的内容原样发送，不脱敏。
- 脱敏可以关，但会有严格警告。关着的时候每个页面顶部都有“恢复脱敏”。
- API Key 存在 macOS 钥匙串，不写进文件。

完整说明见 [PRIVACY.md](PRIVACY.md)。

## 使用前请知道

- 请遵守招聘网站的使用规则，不要高频使用。用不用、怎么用，由你自己决定和负责。
- 如实填写。程序只按你的简历填，不会替你编经历，你也别让它编。
- AI 给的薪资、匹配度、截止时间可能有错，以单位官方公告为准。

## 不是 Mac

自求多福。

- **Windows**：仓库里带了一份 Windows 版 Python（约 18 MB），可以试着双击 `start_windows.bat`。没有测试过，不保证能用。
- **Linux**：可以试 `python3 -B app/server.py`，要自己装好 Chrome。
- 两个系统上都没有钥匙串（Key 只能“只在这次运行里用”）、本机读图和 iCloud 日历。

## 给开发者

- 后端是 Python 标准库，前端是原生 HTML / JS，没有构建步骤。岗位表是 `data/` 里的一个 xlsx。
- 跑测试：`python3 -B tests/run.py`，只跑一部分：`python3 -B tests/run.py library safety`。不联网、不调用真模型；浏览器相关的测试需要 Chrome。
- 常用环境变量：`TOUDI_DATA`（数据放哪）、`TOUDI_NO_BROWSER=1`（启动时不开浏览器）、`TOUDI_BROWSER`（用哪个浏览器打开页面）。
- **提交代码前**先跑 `python3 -B tools/release_check.py`，它会找手机号、证件号、邮箱、密钥、个人路径。想加查自己的姓名、学校，把词写进 `tools/private_words.txt`（不会被提交），再加上 `--words tools/private_words.txt`。
- 提交时建议用 [GitHub 的匿名邮箱](https://docs.github.com/zh/account-and-profile/setting-up-and-managing-your-personal-account-on-github/managing-email-preferences/setting-your-commit-email-address)，不然你的真实邮箱会留在提交记录里。

## 许可证

[MIT](LICENSE)。自带的第三方组件见 [THIRD_PARTY.md](THIRD_PARTY.md)。

本项目和文中提到的任何招聘网站、AI 服务商都没有关系。
