# 时序图（PlantUML）

## 文件

| 文件 | 说明 |
|------|------|
| [aaos-suspend-resume.puml](aaos-suspend-resume.puml) | 车机休眠请求 → 物理休眠(S2R) → 硬件唤醒恢复 |

## 怎么生成图片

任选一种：

### 1. 网页（最快）

1. 打开 https://www.plantuml.com/plantuml/uml/
2. 把 `.puml` 文件内容粘贴进去
3. 右侧自动出图，可下载 PNG/SVG

### 2. VS Code / Cursor 插件

安装插件 **PlantUML**，打开 `.puml` 后按预览快捷键（常见为 `Alt+D`）。

### 3. 命令行

```bash
# 需已安装 Java，并下载 plantuml.jar
java -jar plantuml.jar aaos-suspend-resume.puml
```

会在同目录生成 `aaos-suspend-resume.png`。

## 说明

原图是 UML **时序图**。本仓库这份是按原图结构用 PlantUML 还原的可编辑源码；细节若与你们项目代码不完全一致，改 `.puml` 里对应箭头文字即可。
