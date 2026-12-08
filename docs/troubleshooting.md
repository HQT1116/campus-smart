# 疑难问题记录

更新日期：2026-12-08。本文记录开发过程中排查成本较高的问题，每条包含现象、排查过程、根本原因、解决方案和预防措施，方便后续复用。

## 记录规范

- 按出现时间顺序编号，一条一个问题。
- 每一条至少写清：现象、排查过程、根本原因、解决方案、预防措施。
- 涉及密钥、账号、个人数据的内容一律脱敏或不写。

## 1. Chroma 报 protobuf 版本冲突，前端只显示「资料索引暂不可用」

出现时间：2026-12-08。影响范围：RAG 资料问答、后端聊天接口。

### 现象

- 前端发送问题后提示「生成失败」「资料检索暂不可用」，后端进程本身没有报错，接口返回 200。
- SSE 流里只给出 `code: VECTOR_STORE_UNAVAILABLE`、`message: 资料索引暂时不可用`，没有更具体的信息。
- 单独测试 Embedding、命令行导入向量库都正常，很容易误判成网络或 Embedding 服务的问题。

### 排查过程

1. 先确认 Embedding 服务：命令行多次测试均返回 1024 维，接口正常，排除模型侧。
2. 给向量适配器补日志后复现，拿到真实异常：

   ```
   vector_store_call_failed error_type=VersionError error_message=Detected incompatible Protobuf Gencode/Runtime versions when loading google/rpc/error_details.proto: gencode 6.33.5 runtime 6.31.1...
   ```

3. 对比解释器实际加载路径，发现不带 `-s` 启动后端时，`google.protobuf` 来自用户目录，而不是 campus-smart 环境：
   - 实际加载：`C:\Users\<用户>\AppData\Roaming\Python\Python311\site-packages` 内的 `protobuf 6.31.1`
   - 期望加载：`D:\condaenv\campus-smart\Lib\site-packages` 内的 `protobuf 7.36.2`

### 根本原因

- CPython 的 `site.py` 初始化时先执行 `addusersitepackages()`，再执行 `addsitepackages()`，用户级 `site-packages` 排在虚拟环境前面。遇到同名包会先命中用户目录。
- conda 环境默认保持 `ENABLE_USER_SITE=True`（与 `python -m venv` 不同），所以用户目录里的旧版本一直能覆盖环境内的包。
- 该用户目录里存在一批旧依赖：`protobuf 6.31.1`、`pydantic 2.12.4`、`pydantic-core 2.41.5`、`fastapi 0.165.2`、`uvicorn 0.55.0`、`typing_inspection 0.4.2` 等。这些包本应装在 campus-smart 环境里，说明之前有一次 `pip install` 落到了用户目录。
- `googleapis-common-protos` 的 proto 按 gencode 6.33.5 生成，运行期却用了 6.31.1 的 protobuf，违反「运行时不得低于生成版本」的约束，Chroma 通过 gRPC 加载 `google/rpc/error_details.proto` 时抛 `VersionError`。
- 向量适配器当时把所有非预期异常统一包装成 `VECTOR_STORE_UNAVAILABLE`，把底层错误吞掉，前端只能看到含糊提示。

### 解决方案

- 启动后端时加 `-s`，让解释器忽略用户级 `site-packages`，只用 campus-smart 环境内的包：

  ```powershell
  & 'D:/condaenv/campus-smart/python.exe' -s -m uvicorn app.main:app --reload
  ```

- 等价做法是设置环境变量 `PYTHONNOUSERSITE=1`。
- 清理冲突：用户目录里那批旧包可以卸载。本案例中卸载 `protobuf`、`pydantic`、`pydantic-core`、`fastapi`、`uvicorn` 后重新安装，问题消失。
- 同时补上适配器日志，异常时输出 `error_type`、`error_message`、`cause_type`、`cause_message`，避免再次只看到笼统错误码。

### 预防措施

- 本项目所有后端命令统一带 `-s`（README 和实施文档已同步）。
- 安装依赖时留意 pip 输出里的 `Defaulting to user installation because normal site-packages is not writeable`，出现即说明装错了位置。
- 排查包问题时先看解释器实际加载路径，而不是只看版本号，例如：

  ```powershell
  & 'D:/condaenv/campus-smart/python.exe' -c "import google.protobuf; print(google.protobuf.__file__)"
  ```

- 适配器不要无差别吞异常，至少保留底层 `error_type` 和 `error_message` 用于定位，对外仍返回稳定的业务错误码。
- 不建议直接删整个用户 `site-packages`，里面可能有其它项目的依赖，按冲突包逐个处理即可。