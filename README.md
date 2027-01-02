# Bluebird Skill

用中文写视频提示词、准备参考图、处理视频接缝、修复画面局部和预演连续镜头。五个 Skill 可以分别使用，也可以围绕同一场戏接着做。

| 用哪个 | 什么时候用 | 在 Codex 中调用 |
| --- | --- | --- |
| [提示词撰写](skills/shot-prompt-writer/SKILL.md) | 把口述变成一版可粘贴的镜头词，保留台词、走位和出点 | `$shot-prompt-writer` |
| [参考图生成](skills/reference-image-studio/SKILL.md) | 给每张输入图定用途、写制图词，逐轮核对底图、比例、接触、噪点和质感 | `$reference-image-studio` |
| [视频接缝处理](skills/video-seam-review/SKILL.md) | 排查卡顿、回跳和声音变化，确认条件后可在本机试拼 | `$video-seam-review` |
| [画面局部修复](skills/shot-local-repair/SKILL.md) | 在已有图片或视频里删物、换道具、补细节，处理穿帮与边缘痕迹 | `$shot-local-repair` |
| [连续镜头白模预演](skills/continuous-shot-previs/SKILL.md) | 拍摄前用三维白模排演走位、运镜与触点，检查遮挡和穿碰 | `$continuous-shot-previs` |

**怎么选**　拼起来才顿一下，先查接缝。单看一段就多了一只手，直接做局部修复。如果切镜后手里的东西消失了，先看切点是否跳过了交接，再修保留画面里仍然缺失的部分。

## 一键安装到 Codex

安装好 [Node.js](https://nodejs.org/) 和 Git 后，在终端运行以下命令，即可为当前用户的所有 Codex 项目安装这五个 Skill。

```sh
npx skills add Icerphoenix/Bluebird-Skill --skill "*" -g -a codex -y
```

`-y` 会跳过安装确认。安装后，在 Codex 新对话中输入 `$` 查看技能。已通过这条命令安装的用户可以跳过下面的克隆步骤。

## 用 Git 克隆

使用已安装的 Git。在你希望放置练习项目的位置打开终端，选择一种用法。

### 直接试用五个 Skill

选择一个还不存在的 `Bluebird-demo` 目录。下方命令把仓库放到新项目的 `.agents`，使五个目录正好位于该项目的 `.agents/skills/`。

```sh
git clone https://github.com/Icerphoenix/Bluebird-Skill.git Bluebird-demo/.agents
cd Bluebird-demo
```

先阅读 `.agents/README.md` 和感兴趣的 Skill。用 Codex 打开 **Bluebird-demo** 这个外层文件夹，输入 `$` 查看可用技能，也可以直接复制下面的例子。若当前会话没识别新目录，重新打开项目或重启客户端。普通克隆只下载文件，不会自动启动脚本。

### 只选一项，或放到已有项目

```sh
git clone https://github.com/Icerphoenix/Bluebird-Skill.git
cd Bluebird-Skill
```

从 `skills/` 里选一个或多个子文件夹，**整个文件夹**复制到目标项目的 `.agents/skills/` 下。以写稿为例，最终层级是 `.agents/skills/shot-prompt-writer/SKILL.md`。遇到同名目录先核对本地版本，保留已有修改。多个项目共用时，也可以放到用户目录的 `~/.agents/skills/`。同一项先选一个安装范围。

### 更新下载的副本

用第一种方式时，在 `Bluebird-demo` 里执行 `git -C .agents pull --ff-only`。第二种方式在 `Bluebird-Skill` 里执行 `git pull --ff-only`，再核对并更新自己复制的项目副本。已有改动先保存，冲突时停下比对。

## 复制一句试试

- `$shot-prompt-writer 修表师用右手把蓝票夹推过白线，碰线时说“这回，准了。”固定机位，只给一版正文。`
- `$reference-image-studio 为蓝票夹碰线前一刻写单帧制图词。现在只有口述，只给方案。`
- `$video-seam-review 纸面推演。蓝票夹右边缘的横坐标依次是 506、512、512、518、524，第三个数是新段首帧。只给诊断和复查方法。`
- `$shot-local-repair 画面里多了一支笔，笔尖压在桌面接缝上。只说怎么去掉它，保留旁边的蓝票夹和桌纹。`
- `$continuous-shot-previs 让修表师穿过门，转身触碰墙上的开关。先用示例场景试跑，再让开头多停四帧，核对第 16 帧起的动作和机位。`
- `$reference-image-studio 对照原图和修改版，只评估票夹换色是否影响桌纹、白线和手指，检查原尺寸的噪点与锐度。`

[蓝票夹练习](examples/blue-folder.md) 用同一场戏串起写词、制图与接缝检查，先用文字就能练习。其他支持 Agent Skills 的客户端按各自的目录规则安装。也可把对应的说明和示例交给能读文档的助手。

## 用到哪些工具

- **写词与方案**需要能理解说明的助手。实际生成图片需要自备图像工具、素材使用权限和相应额度。请在传图或使用付费服务前核实授权。
- **参考图审核**可以直接看图。同向、同构图时可用 Python 3 和 FFmpeg 运行[边缘比对脚本](skills/reference-image-studio/scripts/compare_views.py)，按区域定位差异，再看原尺寸的光色与质感。
- **连续镜头白模预演**使用 Python 3、NumPy 和 Pillow 10.1 或更高版本。先在独立环境运行 `python -m pip install numpy "Pillow>=10.1"`，再按[离线试跑](skills/continuous-shot-previs/SKILL.md#离线试跑)运行[示例场景](skills/continuous-shot-previs/scripts/demo.json)。输出主镜头和俯视动画、逐帧检查报告，可选深度数据。
- **人工查接点**可用能逐帧播放的工具。可选本地脚本的环境、适用素材、调用示例和音轨影响见[视频接缝工具说明](skills/video-seam-review/references/tools.md)。运行前先读脚本，使用可信的本地素材和独立副本。
- **画面局部修复**提供[合成与检查方法](skills/shot-local-repair/references/edge-review.md)，实际修改需要相应的图像或视频编辑工具。选装视频接缝处理后，可共用它的定帧比对和局部形变检查工具。
- 个人凭据、原片、运行记录、含路径的扫描结果和带缩略图的报告请留在自己的工作目录。

安装位置见 [Codex Skills](https://developers.openai.com/codex/skills/)。目录格式见 [Agent Skills 规范](https://agentskills.io/specification)。
