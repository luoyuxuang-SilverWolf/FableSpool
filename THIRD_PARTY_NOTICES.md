# 第三方组件

仓库根目录的 MIT 许可证适用于 FableSpool 自有代码。以下组件适用其各自的许可条款。

- IBM Plex Sans、IBM Plex Mono 适用 SIL Open Font License。许可证随 [字体文件](desktop/frontend/public/fonts/plex-OFL.txt) 分发。
- React、Three.js、Zustand、TanStack Query、clsx、fflate 和 Lucide 的版本由 [前端锁文件](desktop/frontend/package-lock.json) 记录。前端依赖的许可原文随 Windows 安装包分发。
- Tauri 和官方插件适用 MIT 或 Apache-2.0。原始条款随 [Rust 锁文件](desktop/src-tauri/Cargo.lock) 对应的包提供。 [Tauri 源码及许可](https://github.com/tauri-apps/tauri)
- Windows 安装包使用 Python、PyInstaller 和几何处理依赖，版本见 [构建依赖](desktop/requirements-build.txt)。嵌入式 Python 与几何库的许可证文件随运行时分发。 [Python 许可证](https://docs.python.org/3/license.html) · [PyInstaller 许可证](https://pyinstaller.org/en/stable/license.html)
- Blender、FreeCAD、Ollama、ComfyUI 和模型权重由用户按需要获取。模型许可见模型提供方的发布页。 [混元检查点](https://huggingface.co/Comfy-Org/Hunyuan-3D-2.0) · [Ollama Qwen2.5](https://ollama.com/library/qwen2.5)
