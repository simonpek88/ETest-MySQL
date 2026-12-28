# -*- coding: utf-8 -*-
"""登录、会话恢复、人脸录入与登出。"""
import datetime
import os
import time

import streamlit as st
import streamlit_antd_components as sac

from app.audit import logKeyAction, updateKeyAction
from app.config import APP_VERSION, APPNAME_CN, APPNAME_EN, LOGIN_TOKEN_KEY, SESSION_IDLE_TIMEOUT
from app.db import close_session, session
from app.paths import ID_PHOTOS, ensure_dir
from app.services.ai_local import local_server_available
from app.services.crypto import verify_password
from app.state import K
from app.ui.common import (
    _make_login_token,
    _parse_login_token,
    is_valid_table_name,
    ls_get,
    ls_remove,
)
from commFunc import (
    execute_sql,
    execute_sql_and_commit,
    getParam,
    quote_identifier,
    updateActionUser,
    updatePyFileinfo,
)
from commModules import ClearTables, getVerInfo
from face_login import (
    face_login_cv,
    face_login_webrtc,
    get_file_sha256,
    open_local_camera,
    read_local_frame,
    release_local_camera,
    save_local_frame,
    update_face_data,
)
from gen_badges import gen_badge


def restore_login_from_token():
    _, cur = session()
    token = ls_get(LOGIN_TOKEN_KEY)
    if not isinstance(token, str) or not token:
        return False
    parsed = _parse_login_token(token)
    rows = execute_sql(cur,
                       "SELECT userName, userCName, userType, StationCN FROM users WHERE userName = %s",
                       (parsed[0],)) if parsed else []
    if not parsed or not rows:
        ls_remove(LOGIN_TOKEN_KEY)
        return False
    userName, loginTime, examType = parsed
    row = rows[0]
    st.session_state[K.logged_in] = True
    st.session_state[K.userPwRecheck] = False
    st.session_state[K.userName] = row[0]
    st.session_state[K.userCName] = row[1]
    st.session_state[K.userType] = row[2]
    st.session_state[K.StationCN] = row[3]
    st.session_state[K.examLimit] = getParam("同场考试次数限制", row[3])
    st.session_state[K.curQues] = 0
    st.session_state[K.examChosen] = False
    st.session_state[K.delExam] = True
    st.session_state[K.tooltipColor] = "#ed872d"
    st.session_state[K.loginTime] = loginTime
    st.session_state[K.last_activity] = time.time()
    st.session_state[K.examType] = examType
    if examType == "training":
        st.session_state[K.examName] = "练习题库"
        st.session_state[K.examRandom] = True
    else:
        st.session_state[K.examRandom] = bool(getParam("考试题库每次随机生成", row[3]))
    # 本地模型服务只在登录成功时探活一次，后续 rerun 直接复用结果
    st.session_state[K.local_llm_available] = local_server_available(timeout=0.5)
    return True


def delOutdatedTable():
    conn, cur = session()
    tables_to_drop = []
    if st.session_state.get(K.examType) == "exam":
        # 考试模式：保留个人副本供断线/刷新恢复，仅清理候选池
        pool_table = st.session_state.get(K.examTable)
        if pool_table:
            tables_to_drop.append(pool_table)
    else:
        if st.session_state.get(K.examRandom) and st.session_state.get(K.examTable):
            tables_to_drop.append(st.session_state[K.examTable])
        if st.session_state.get(K.examFinalTable):
            tables_to_drop.append(st.session_state[K.examFinalTable])
    for table_name in tables_to_drop:
        if is_valid_table_name(table_name):
            execute_sql_and_commit(conn, cur, sql=f"DROP TABLE IF EXISTS {quote_identifier(table_name)}")
        else:
            raise ValueError(f"Invalid table name detected: {table_name}")


@st.fragment(run_every=0.2)
def local_camera_preview():
    cap = st.session_state.get(K.local_cap)
    frame = read_local_frame(cap)
    if frame is not None:
        st.session_state[K.portrait_current_frame] = frame
        st.image(frame, channels="BGR", width=400)


def get_users_portrait():
    _, cur = session()
    st.subheader("录入人脸数据", divider="green")
    st.markdown(":red[仅限录入本人图像]")

    # 单独同意（个人信息保护法 / 人脸识别技术应用安全管理办法要求）
    st.info(
        "本人已知悉并同意：为登录身份核验与考试防替考之目的，采集本人面部图像并转换为 128 维特征向量，"
        "仅存储于本单位系统、仅用于身份比对，不用于其他用途，不对外提供。"
        "本人可撤回同意并要求删除人脸数据。详见《人脸信息单独同意告知书》与《个人信息保护影响评估报告》。"
    )
    if not st.session_state.get(K.face_consent, False):
        agreed = st.checkbox("我已阅读并同意上述人脸信息处理事项", key="face_consent_checkbox")
        if agreed:
            st.session_state[K.face_consent] = True
            consent_conn, consent_cur = session()
            execute_sql_and_commit(
                consent_conn, consent_cur,
                "INSERT INTO keyactionlog(userName, userCName, StationCN, userAction, actionDate) VALUES(%s, %s, %s, %s, %s)",
                (st.session_state[K.userName], st.session_state[K.userCName],
                 st.session_state[K.StationCN], "同意人脸信息采集与核验", int(time.time())),
            )
            st.rerun()
        st.warning("请先勾选同意后再录入人脸。")
        return
    if st.session_state[K.userType] in ('admin', 'supervisor'):
        sql = """SELECT userName, userCName from users
                 WHERE StationCN = %s
                 ORDER BY userCName COLLATE utf8mb4_zh_0900_as_cs, ID"""
        rows = execute_sql(cur, sql, (st.session_state[K.StationCN],))
        userID = [row[0] for row in rows]
        userLabel = {row[0]: f'{row[1]} | {row[0]}' for row in rows}
        userNameMap = {row[0]: row[1] for row in rows}
        img_userName = st.selectbox("请选择录入用户", options=userID, format_func=lambda x: userLabel[x])
        img_userCName = userNameMap.get(img_userName, "")
    else:
        img_userName = st.session_state[K.userName]
        img_userCName = st.session_state[K.userCName]
        st.markdown(f'##### 当前用户: :blue[{img_userCName}]')

    if st.session_state.get(K.portrait_user) != img_userName:
        st.session_state[K.portrait_user] = img_userName
        st.session_state[K.portrait_pic_file] = None

    host = getattr(st.context, 'headers', {}).get('host', '')
    client_local = str(host).startswith('localhost')
    img_file_buffer = None
    if client_local:
        st.caption("当前使用本地摄像头实时预览，不需要浏览器授权")
        cap = st.session_state.get(K.local_cap)
        if cap is None or not hasattr(cap, 'isOpened') or not cap.isOpened():
            cap = open_local_camera()
            st.session_state[K.local_cap] = cap
        if cap is None:
            st.error("未检测到本地摄像头或摄像头被占用")
        else:
            local_camera_preview()
            col1, col2 = st.columns(2)
            with col1:
                if st.button("拍摄照片", disabled=img_userName is None or st.session_state.get(K.portrait_current_frame) is None):
                    frame = st.session_state.get(K.portrait_current_frame)
                    if img_userName is None:
                        st.error("请先选择要录入的用户")
                    elif frame is None:
                        st.error("未获取到摄像头画面，请等待预览正常后再拍")
                    else:
                        pic_file = save_local_frame(frame, img_userName)
                        if pic_file:
                            st.session_state[K.portrait_pic_file] = pic_file
                        else:
                            st.error("照片保存失败，请检查 ID_Photos 目录权限后重试")
            with col2:
                if st.button("停止预览"):
                    release_local_camera(st.session_state.get(K.local_cap))
                    st.session_state[K.local_cap] = None
                    st.session_state[K.portrait_current_frame] = None
                    st.rerun()
        pic_file = st.session_state.get(K.portrait_pic_file)
        if pic_file and os.path.exists(pic_file):
            st.image(pic_file, width=400, caption="已拍照片")
        btn_save_picture = st.button("生成人脸数据", disabled=not pic_file or img_userName is None)
    else:
        st.caption("如浏览器要求摄像头权限请允许；局域网 HTTP 访问请改用 localhost 或 HTTPS")
        img_file_buffer = st.camera_input("获取人脸图像", width=800)
        btn_save_picture = st.button("生成人脸数据", disabled=img_file_buffer is None or img_userName is None)

    if btn_save_picture:
        if client_local:
            pic_file = st.session_state.get(K.portrait_pic_file)
            if not pic_file or not os.path.exists(pic_file):
                st.toast("请先拍摄照片，再生成人脸数据")
                pic_file = None
        else:
            if img_file_buffer is None:
                st.toast("未拍摄到照片，请先用摄像头拍照")
                pic_file = None
            else:
                ensure_dir(ID_PHOTOS)
                pic_file = f"{ID_PHOTOS}/{img_userName}_{int(time.time() * 1000)}.jpg"
                with open(pic_file, "wb") as f:
                    f.write(img_file_buffer.getvalue())
        if pic_file and os.path.exists(pic_file):
            file_hash = get_file_sha256(pic_file)
            faceReady = update_face_data(pic_file)
            sql = "SELECT ID from users_face_data where userName = %s and file_hash = %s"
            if execute_sql(cur, sql, (img_userName, file_hash)):
                st.toast(f"{img_userCName} 人脸数据录入成功")
                updateActionUser(st.session_state[K.userName], f"录入{img_userCName}人脸数据", st.session_state[K.loginTime])
                st.session_state[K.portrait_pic_file] = None
            elif not faceReady:
                st.session_state[K.portrait_pic_file] = None
                st.toast(f"{img_userCName} 照片里没识别到人脸，请在光线充足处重拍")
            else:
                st.session_state[K.portrait_pic_file] = None
                st.toast(f"{img_userCName} 未获取到人脸数据，请重拍")
        else:
            st.toast(f"{img_userCName} 人脸数据获取失败，请先拍摄照片")


def login_success(result, examType, login_area=None):
    conn, cur = session()
    st.toast(f"用户: {result[0][1]} 登录成功, 欢迎回来")
    if login_area:
        login_area.empty()
    st.session_state[K.logged_in] = True
    st.session_state[K.userPwRecheck] = False
    st.session_state[K.userName] = result[0][0]
    st.session_state[K.userCName] = result[0][1]
    st.session_state[K.userType] = result[0][2]
    st.session_state[K.StationCN] = result[0][3]
    st.session_state[K.examLimit] = getParam("同场考试次数限制", st.session_state[K.StationCN])
    st.session_state[K.curQues] = 0
    st.session_state[K.examChosen] = False
    st.session_state[K.delExam] = True
    st.session_state[K.tooltipColor] = "#ed872d"
    st.session_state[K.loginTime] = int(time.time())
    st.session_state[K.last_activity] = time.time()
    # 两种登录方式都必须初始化 examType，否则主界面会报 AttributeError
    if examType == "练习":
        st.session_state[K.examType] = "training"
        st.session_state[K.examName] = "练习题库"
        st.session_state[K.examRandom] = True
    elif examType == "考试":
        st.session_state[K.examType] = "exam"
        st.session_state[K.examRandom] = bool(getParam("考试题库每次随机生成", st.session_state[K.StationCN]))
    # 本地模型服务只在登录成功时探活一次，后续作答不重复请求
    st.session_state[K.local_llm_available] = local_server_available(timeout=0.5)
    # 更新登录时间
    sql = ("UPDATE users set activeUser = 1, loginTime = %s, activeTime_session = 0, "
           "actionUser = '空闲' where userName = %s")
    execute_sql_and_commit(conn, cur, sql,
                           (st.session_state[K.loginTime], st.session_state[K.userName]))
    # 更新访问次数
    sql = "UPDATE verinfo set pyLM = pyLM + 1 where pyFile = 'visitcounter'"
    execute_sql_and_commit(conn, cur, sql)
    # 更新版本信息
    updatePyFileinfo()
    # 生成Badge
    verinfo, verLM, likeCM = getVerInfo()
    app_version = f'{APP_VERSION}.{verinfo}'
    app_lm = time.strftime('%Y-%m-%d %H:%M', time.localtime(verLM))
    gen_badge(conn, cur, [], 'MySQL', APPNAME_EN, app_version, app_lm)
    # 更新登录记录
    login_record()
    ClearTables()
    st.session_state[K.pending_login_token] = _make_login_token(
        st.session_state[K.userName], st.session_state[K.loginTime], st.session_state[K.examType])
    st.rerun()


def render_exam_face_gate():
    """考试开始前 1:1 人脸核验（防替考）。返回 True 表示已通过，可继续考试。

    按「场次+考生」缓存核验结果，本场考试内后续 rerun 不重复核验；
    换场次或重新登录后需重新核验。核验只在本机比对 128 维特征向量，不出网。
    """
    stationCN = st.session_state.get(K.StationCN, "")
    userName = st.session_state.get(K.userName)
    examName = st.session_state.get(K.examName, "")
    gate_key = f"{userName}|{stationCN}|{examName}"
    if st.session_state.get(K.exam_face_verified) == gate_key:
        return True

    # 检查该考生是否已录入人脸数据
    _, cur = session()
    face_rows = execute_sql(
        cur, "SELECT Count(ID) from users_face_data where userName = %s and StationCN = %s",
        (userName, stationCN),
    )
    if not face_rows or not face_rows[0][0]:
        st.error("本场考试已开启防替考人脸核验，但你尚未录入人脸数据。请先在登录页录入本人人脸后再参加考试。")
        return False

    st.subheader(":orange[考试前身份核验]", divider="rainbow")
    st.markdown(f"考生 :red[{st.session_state.get(K.userCName, '')}]，场次 :red[{examName}]。请点击 **Take Photo** 拍摄本人面部完成核验，照片比对后立即销毁。")
    st.caption("若提示 This app would like to use your camera，请先允许浏览器摄像头权限；局域网 HTTP 访问请改用 localhost 或 HTTPS 后刷新。")
    cam_key = f"exam_face_cam_{st.session_state.get(K.face_cam_key, 0)}"
    img_file_buffer = st.camera_input("获取人脸图像", width=800, key=cam_key)
    if img_file_buffer is not None:
        ensure_dir(ID_PHOTOS)
        cap_file = f"{ID_PHOTOS}/exam_snapshot_{int(time.time() * 1000)}.jpg"
        with open(cap_file, "wb") as f:
            f.write(img_file_buffer.getvalue())
        result = None
        try:
            with st.spinner("正在核验身份，请稍候..."):
                result = face_login_webrtc(stationCN, cap_file, only_user_name=userName)
        finally:
            if os.path.exists(cap_file):
                os.remove(cap_file)
        if result:
            matched_name = result[0][0] if isinstance(result, (list, tuple)) and result else None
            if matched_name == userName:
                st.session_state[K.exam_face_verified] = gate_key
                st.success("身份核验通过，正在进入考试...")
                st.rerun()
                return True
        st.session_state[K.face_cam_key] = st.session_state.get(K.face_cam_key, 0) + 1
        st.error("人脸核验未通过，请本人正对摄像头重试，或联系管理员。")
        st.rerun()
    return False


def render_face_capture():
    stationCN = st.session_state.get(K.face_station)
    examType = st.session_state.get(K.face_exam_type)
    only_user_name = st.session_state.get(K.face_user_name)
    st.subheader("人脸识别", divider="green")
    st.markdown('请点击 :red[Take Photo] 获取人脸图像，识别后照片会自动销毁，请放心使用')
    st.caption("若下方提示 This app would like to use your camera，请先在浏览器地址栏允许摄像头权限；局域网 HTTP 访问请改用 localhost 或 HTTPS 后刷新。")
    img_file_buffer = st.camera_input("获取人脸图像", width=800, key=f"face_cam_{st.session_state.get(K.face_cam_key, 0)}")
    if img_file_buffer is not None:
        bytes_data = img_file_buffer.getvalue()
        ensure_dir(ID_PHOTOS)
        cap_file = f"{ID_PHOTOS}/snapshot_{int(time.time() * 1000)}.jpg"
        with open(cap_file, "wb") as f:
            f.write(bytes_data)
        result = None
        if os.path.exists(cap_file):
            with st.spinner("正在识别人脸，请稍候..."):
                result = face_login_webrtc(stationCN, cap_file, only_user_name=only_user_name)
            os.remove(cap_file)
        if result:
            st.success("人脸识别通过，正在登录...")
            st.session_state[K.face_login_pending] = False
            login_success(result, examType, None)
        else:
            st.session_state[K.face_login_message] = ('error', "人脸识别失败，请重新选择用户后重试，或改用密码登录")
            st.session_state[K.face_login_pending] = False
            st.rerun()


@st.fragment
def login():
    _, cur = session()
    # 显示应用名称
    st.markdown(f"<font face='微软雅黑' color=purple size=20><center>**{APPNAME_CN}**</center></font>", unsafe_allow_html=True)
    if st.session_state.get(K.face_login_message):
        msg_type, msg_text = st.session_state.pop(K.face_login_message)
        if msg_type == 'error':
            st.error(msg_text)
        else:
            st.info(msg_text)
    # 与 GRU-PA 一致：localhost 用本地摄像头，其他地址用浏览器摄像头
    host = getattr(st.context, 'headers', {}).get('host', '')
    client_local = str(host).startswith('localhost')
    if st.session_state.get(K.face_login_pending):
        render_face_capture()
        return
    station_index = 2
    # 登录表单容器
    login = st.empty()
    with login.container(border=True):
        sql = "SELECT DISTINCT(StationCN) from users order by StationCN"
        rows = execute_sql(cur, sql)
        station_type = st.selectbox(label="请选择站点", options=[row[0] for row in rows], index=station_index)
        sql = """SELECT userName, userCName, StationCN from users
                 WHERE StationCN = %s
                 ORDER BY userCName COLLATE utf8mb4_zh_0900_as_cs, ID"""
        rows = execute_sql(cur, sql, (station_type,))
        userID = [row[0] for row in rows]
        userLabel = {row[0]: f'{row[1]} | {row[0]}' for row in rows}
        userName = st.selectbox("请选择用户", options=userID, format_func=lambda x: userLabel[x], index=None)

        # 只有选中用户且该用户存在人脸数据时，才允许选人脸识别
        if userName is not None:
            sql = "SELECT Count(ID) from users_face_data where userName = %s and StationCN = %s"
            face_rows = execute_sql(cur, sql, (userName, station_type))
            face_login_available = bool(face_rows and face_rows[0][0] > 0)
        else:
            face_login_available = False

        # 用户密码输入框
        userPassword = st.text_input("请输入密码", max_chars=8, placeholder="用户初始密码为1234", type="password", autocomplete="off")

        # 登录方式：左=密码登录，右=人脸识别登录（toggle/segmented）
        face_disabled = not face_login_available
        segmented_args = {
            "items": [
                sac.SegmentedItem(label="密码登录", icon="key"),
                sac.SegmentedItem(label="人脸识别登录", icon="camera", disabled=face_disabled),
            ],
            "align": "start",
            "color": "green",
            "key": "login_type",
        }
        if face_disabled:
            segmented_args["index"] = 0
        login_type = sac.segmented(**segmented_args)
        if userName is not None and not face_login_available:
            st.caption("当前用户未录入人脸数据，只能使用密码登录")

        # 模式选择
        examType = sac.segmented(
            items=[
                sac.SegmentedItem(label="练习", icon="pen"),
                sac.SegmentedItem(label="考试", icon="card-list"),
            ], align="start", color='red'
        )

        # 登录按钮
        buttonLogin = st.button("登录")

        # 如果点击了登录按钮
        result = None
        if buttonLogin:
            if login_type == "密码登录":
                # 如果用户编码和密码不为空
                if userName and userPassword:
                    # 验证用户密码（Argon2 哈希校验）
                    if not verifyUserPW(userName, userPassword)[0]:
                        logKeyAction(userName or "", "", "", "登录失败(密码错误)")
                        st.error("登录失败, 请检查密码, 若忘记密码请联系管理员重置")
                    else:
                        loginParams = (userName,)
                        if examType == "练习":
                            st.session_state[K.examType] = "training"
                            st.session_state[K.examName] = "练习题库"
                            sql = "SELECT userName, userCName, userType, StationCN from users where userName = %s"
                        elif examType == "考试":
                            st.session_state[K.examType] = "exam"
                            sql = "SELECT userName, userCName, userType, StationCN from users where userName = %s and activeUser = 0"
                        else:
                            sql = ""
                        result = execute_sql(cur, sql, loginParams) if sql else None
                        if not result:
                            logKeyAction(userName, "", "", "登录失败(别处已登录)")
                            st.error("登录失败, 用户已经在别处登录, 请联系管理员解决")
                else:
                    st.warning("请选择用户并输入密码")
            elif login_type == "人脸识别登录":
                if userName is None:
                    st.warning("请先选择用户后再进行人脸识别")
                elif client_local:
                    st.info("正在启动人脸识别(local-cam), 请稍等...")
                    result = face_login_cv(station_type, only_user_name=userName)
                    if not result:
                        logKeyAction(userName or "", "", "", "登录失败(人脸识别失败)")
                        st.error("人脸识别失败，请重新选择用户后重试，或改用密码登录")
                else:
                    st.info("正在启动人脸识别(web-cam), 请稍等...")
                    st.session_state[K.face_cam_key] = st.session_state.get(K.face_cam_key, 0) + 1
                    st.session_state[K.face_login_pending] = True
                    st.session_state[K.face_station] = station_type
                    st.session_state[K.face_user_name] = userName
                    st.session_state[K.face_exam_type] = examType
                    login.empty()
                    st.rerun()
        if result:
            login_success(result, examType, login)


def check_session_timeout():
    """空闲超时检查：超过 SESSION_IDLE_TIMEOUT 秒无操作则自动登出。"""
    last = st.session_state.get(K.last_activity)
    if last is None:
        st.session_state[K.last_activity] = time.time()
        return
    if time.time() - last > SESSION_IDLE_TIMEOUT:
        logout(timeout=True)
    else:
        st.session_state[K.last_activity] = time.time()


def touch_session():
    """刷新会话活动时间（供 fragment 内交互调用，避免答题中被误判空闲）。"""
    st.session_state[K.last_activity] = time.time()


def logout(timeout=False):
    conn, cur = session()
    # 清会话前先写审计（updateKeyAction 依赖 session_state 中的用户信息）
    try:
        updateKeyAction("会话超时自动登出" if timeout else "登出")
    except Exception:
        pass
    # 清除浏览器端的持久化登录 token
    ls_remove(LOGIN_TOKEN_KEY)
    try:
        # 更新用户状态为未激活，并更新会话时间
        sql = ("UPDATE users set activeUser = 0, activeTime = activeTime + activeTime_session, "
               "activeTime_session = 0 where userName = %s")
        execute_sql_and_commit(conn, cur, sql, (st.session_state[K.userName],))
        # 删除过时的表
        delOutdatedTable()

    finally:
        # 释放本地摄像头预览
        release_local_camera(st.session_state.get(K.local_cap))
        # 关闭游标并归还本会话数据库连接
        cur.close()
        close_session()

    # 清除会话状态，保留标记避免下次运行又从 token 自动登录
    # 循环内删除键，必须先复制键列表，避免迭代中修改字典报错
    for key in list(st.session_state.keys()):
        if key != 'skip_login_restore':
            del st.session_state[key]
    st.session_state[K.skip_login_restore] = True

    # 重新运行当前脚本
    st.rerun()


def verifyUserPW(vUserName, vUserPW):
    _, cur = session()
    st.session_state[K.userPwRecheck] = False
    sql = "SELECT userPassword from users where userName = %s"
    pwTable = execute_sql(cur, sql, (vUserName,))
    if pwTable and verify_password(vUserPW, pwTable[0][0]):
        st.session_state[K.userPwRecheck] = True
    return st.session_state[K.userPwRecheck], pwTable[0][0] if pwTable else ""


def login_record():
    conn, cur = session()
    sql = "INSERT INTO login_rec (userName, userCName, StationCN, login_date) VALUES (%s, %s, %s, %s)"
    execute_sql_and_commit(conn, cur, sql, (st.session_state[K.userName], st.session_state[K.userCName], st.session_state[K.StationCN], datetime.datetime.now()))
