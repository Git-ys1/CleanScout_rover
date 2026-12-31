# Vizanti M1 第三方清单

固定上游：<https://github.com/MoffKalast/vizanti/tree/1eb2d3b158a1aeab445440ec9d90dcdb6b2acafb>，ROS1。

源码归档 SHA256：`fb592f06a245764077fe716aeee95e172ab47c5f765efcbc0ea2720224f8194e`。获取、校验和原始声明保留由 `scripts/fetch-vizanti.py` 完成；目录 `.vendor/vizanti` 忽略，不纳入主仓源码提交。

| 实际使用 | 许可及作者 | 原始声明路径（上游） |
| --- | --- | --- |
| Vizanti 页面、模板、CSS、Worker、SVG/PNG 资源、TF 与视图模块 | BSD-3-Clause，2023 Vid Rijavec | LICENSE |
| ROSLIB 浏览器协议客户端 | BSD，2014 Worcester Polytechnic Institute、Robert Bosch LLC、Yujin Robot | public/js/lib/roslibjs_LICENSE.txt |
| Quaternion.js 坐标变换 | MIT，2017 Robert Eisele | public/js/lib/quaternionjs_LICENSE.txt |

原始许可全文副本位于同目录 `licenses/`，包含版权、条件和免责声明。上游归档还携带 nipplejs（MIT，Yoann Moinet）；本轮不提供遥控组件、不加载或提供该库，归档中的原始声明保持原样。原版模板以外的 assets 仍仅限归档内的静态资源，不接受客户端文件路径。

本轮适配在 `backend/src/navigation/vizanti.js` 与 `client/`；未修改忽略目录内的上游源码：替换同源连接和配置持久化模块、禁用新增组件入口、删除地图管理服务代码、隐藏管理表单/删除按钮、TF 消息类型更正为 ROS1 tf2_msgs/TFMessage、JSON 编码、静态 TF 队列长度设为 1、为根模板填充受限资源地址。

中文文字、图标名称、窗口关闭与键盘交互由独立的 `client/zh-cn.js`、`cleanscout.css` 适配；没有翻译或改写 ROS 话题、坐标系和消息数据，也没有替换原版绘制算法。原版 img/object 图标的刷新回调均保留。

仅按需提供原版 read-only 模板，不分发目标、初始位姿、遥控、节点管理、录包、参数修改组件。原版图层控件与平移缩放保留。项目自用不代表上游作者背书。若未来分发构建产物，必须连同本清单和许可全文打包；本轮未发布任何产物。

新增开发测试工具 `@playwright/test` 固定为 1.66.1（Microsoft，Apache-2.0），仅用于本地测试、不进入页面运行包。完整依赖版本以 package-lock.json 为准。原版库再升级时需重新核对模板适配断言、协议和许可，不能替换为浮动分支。
