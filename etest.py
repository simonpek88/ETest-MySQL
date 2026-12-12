# coding utf-8
import base64
import datetime
import hashlib
import hmac
import importlib.metadata
import json
import os
import re
import time

import folium
import nivo_chart as nc
import openpyxl
import pandas as pd
import plotly.graph_objects as go
import pydeck as pdk
import streamlit as st
import streamlit_antd_components as sac
from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Pt, RGBColor
from folium.plugins import HeatMap, MiniMap
from PIL import Image, ImageDraw, ImageFont
from pybadges import badge
from streamlit_extras.metric_cards import style_metric_cards
from streamlit_folium import st_folium
from streamlit_javascript import st_javascript
from streamlit_timeline import st_timeline
from xlsxwriter.workbook import Workbook

import db_tool
import project_rag
import regFunc
import regUI
from commFunc import (GenerAdaptiveExam, GenerExam, _read_master_key,
                      aiAnalysisJson_AI, deepseek_AI, deepseek_AI_GenerQues,
                      delete_question_analysis, distributeSourceCounts,
                      ensureUserAbilityProfileTable, examEvaluateJson_AI,
                      execute_sql, execute_sql_and_commit, fibJudgeJson_AI,
                      getParam, get_question_analysis, getUserAbilityProfile,
                      getUserEDKeys,
                      is_answer_consistent, kimi_AI, kimi_AI_GenerQues,
                      normalize_identifier_part, normalizeAbilityProfile,
                      normalizeSourceRatios, quote_identifier,
                      save_question_analysis, saveUserAbilityProfile,
                      shortAnswerJudgeJson_AI, tongyi_AI, tongyi_AI_fib,
                      tongyi_AI_GenerQues, updateActionUser, updatePyFileinfo,
                      wrongBookProfileEvaluateJson_AI)
from commModules import (ClearTables, clearModifyQues, get_update_content,
                         getStationCNALL, getVerInfo, reviseQues)
from face_login import (face_login_cv, face_login_webrtc, get_file_sha256,
                        open_local_camera, read_local_frame,
                        release_local_camera, save_local_frame,
                        update_face_data)
from gd_weather import get_city_weather
from gen_badges import gen_badge
from app.config import (APPNAME_CN, APPNAME_EN, APP_VERSION, EMOJI,
                        LOGIN_TOKEN_KEY, LOGIN_TOKEN_TTL)
from app.state import K
from app.paths import (CERT_IMAGES, CHANGELOG_FILE, COMPONENTS, DEMO,
                       EXAM_RESULT, FONTS, ID_PHOTOS, IMAGES, INPUT_QUES,
                       LICENSE_FILE, QUES_DOC, QUES_REFER, README_FILE,
                       ensure_dir)
from mysql_pool import get_connection

# cSpell:ignoreRegExp /[^\s]{16,}/
# cSpell:ignoreRegExp /\b[A-Z]{3,15}\b/g
# cSpell:ignoreRegExp /\b[A-Z]\b/g


def ls_get(key):
    return st_javascript(f"localStorage.getItem('{key}');", key=f"ls_get_{key}")


def ls_set(key, value):
    value = json.dumps(str(value), ensure_ascii=False)
    return st_javascript(f"localStorage.setItem('{key}', {value});", key=f"ls_set_{key}")


def ls_remove(key):
    return st_javascript(f"localStorage.removeItem('{key}');", key=f"ls_remove_{key}")


def _make_login_token(userName, loginTime, examType):
    payload = f"{userName}|{loginTime}|{loginTime + LOGIN_TOKEN_TTL}|{examType}"
    signature = hmac.new(_read_master_key().encode('utf-8'),
                         payload.encode('utf-8'), hashlib.sha256).hexdigest()
    raw = f"{payload}|{signature}".encode('utf-8')
    return base64.urlsafe_b64encode(raw).decode('ascii')


def _parse_login_token(token):
    try:
        raw = base64.urlsafe_b64decode(token.encode('ascii')).decode('utf-8')
        userName, loginTime, expiry, examType, signature = raw.split('|')
        payload = f"{userName}|{loginTime}|{expiry}|{examType}"
        expected = hmac.new(_read_master_key().encode('utf-8'),
                            payload.encode('utf-8'), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(signature, expected):
            return None
        if int(expiry) < int(time.time()):
            return None
        return int(userName), int(loginTime), examType
    except Exception:
        return None


def restore_login_from_token():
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
    st.session_state[K.examType] = examType
    if examType == "training":
        st.session_state[K.examName] = "练习题库"
        st.session_state[K.examRandom] = True
    else:
        st.session_state[K.examRandom] = bool(getParam("考试题库每次随机生成", row[3]))
    return True


@st.fragment
def updateKeyAction(keyAction):
    now = int(time.time())
    # 构建查询SQL语句
    sql = "SELECT ID from keyactionlog where userName = %s and userCName = %s and userAction = %s and actionDate = %s"
    params = (st.session_state[K.userName], st.session_state[K.userCName], keyAction, now)
    # 执行SQL查询
    if not execute_sql(cur, sql, params):
        # 如果查询结果为空，则执行插入操作
        # 构建插入SQL语句
        sql = "INSERT INTO keyactionlog(userName, userCName, StationCN, userAction, actionDate) VALUES(%s, %s, %s, %s, %s)"
        params = (st.session_state[K.userName], st.session_state[K.userCName], st.session_state[K.StationCN], keyAction, now)
        # 执行SQL插入并提交事务
        execute_sql_and_commit(conn, cur, sql, params)


@st.fragment
def getUserCName(sUserName, sType="Digit"):
    errorInfo = ""

    # 判断sType是否为"Digit"
    if sType.capitalize() == "Digit":
        # 使用正则表达式去除非数字和小数点字符
        cop = re.compile('[^0-9^.]')
        inputStr = cop.sub('', sUserName)
        # 如果原字符串长度与过滤后的字符串长度相等，说明原字符串只包含数字和小数点
        if len(sUserName) == len(inputStr):
            sql = f"SELECT userCName, StationCN from users where userName = {sUserName}"
        else:
            sql = ""
            errorInfo = "请输入纯数字用户编码"

    # 判断sType是否为"Str"
    elif sType.capitalize() == "Str":
        sql = f"SELECT userCName, StationCN from users where userCName = '{sUserName}'"

    # 其他情况
    else:
        sql = ""

    # 如果sql不为空
    if sql != "":
        rows = execute_sql(cur, sql)
        if rows:
            st.session_state[K.userCName] = rows[0][0]
            st.session_state[K.StationCN] = rows[0][1]
        else:
            st.session_state[K.userCName] = "未找到"
            st.session_state[K.StationCN] = "未找到"

    # 如果sql为空
    else:
        if errorInfo != "":
            st.error(errorInfo)
        st.session_state[K.userCName] = ""
        st.session_state[K.StationCN] = ""


def is_valid_table_name(table_name):
    """简单校验表名是否为合法的数据库标识符"""
    import re
    return bool(re.match(r'^[\w\d_]+$', table_name))


def delOutdatedTable():
    tables_to_drop = []
    if st.session_state[K.examRandom] and K.examTable in st.session_state:
        tables_to_drop.append(st.session_state[K.examTable])
    if K.examFinalTable in st.session_state:
        tables_to_drop.append(st.session_state[K.examFinalTable])
    for table_name in tables_to_drop:
        if is_valid_table_name(table_name):
            execute_sql_and_commit(conn, cur, sql=f"DROP TABLE IF EXISTS {table_name}")
        else:
            raise ValueError(f"Invalid table name detected: {table_name}")


def changePassword():
    # 显示密码修改页面标题
    st.write("### :red[密码修改]")
    # 创建一个带有边框的容器
    changePW = st.empty()
    with changePW.container(border=True):
        # 输入原密码
        oldPassword = st.text_input("请输入原密码", max_chars=8, type="password", autocomplete="off")
        # 输入新密码
        newPassword = st.text_input("请输入新密码", max_chars=8, type="password", autocomplete="off")
        # 再次输入新密码以确认
        confirmPassword = st.text_input("请再次输入新密码", max_chars=8, placeholder="请与上一步输入的密码一致", type="password", autocomplete="new-password")
        # 确认修改按钮
        buttonSubmit = st.button("确认修改")

    # 检查原密码是否为空
    if oldPassword:
        # 验证用户原密码
        verifyUPW = verifyUserPW(st.session_state[K.userName], oldPassword)
        if verifyUPW[0]:
            oldPassword = verifyUPW[1]
        # 构造SQL查询语句，验证用户名和密码是否匹配
        sql = f"SELECT ID from users where userName = {st.session_state[K.userName]} and userPassword = '{oldPassword}'"
        if execute_sql(cur, sql):
            # 检查新密码和确认密码是否填写且一致
            if newPassword and confirmPassword and newPassword != "":
                if newPassword == confirmPassword:
                    # 确认修改按钮是否被点击
                    if buttonSubmit:
                        # 加密新密码
                        newPassword = getUserEDKeys(newPassword, "enc")
                        # 构造SQL更新语句，更新用户密码
                        sql = f"UPDATE users set userPassword = '{newPassword}' where userName = {st.session_state[K.userName]}"
                        # 执行SQL语句并提交
                        execute_sql_and_commit(conn, cur, sql)
                        # 记录用户密码修改操作
                        updateKeyAction("用户密码修改")
                        # 显示密码修改成功提示，并要求重新登录
                        st.toast("密码修改成功, 请重新登录")
                        # 登出用户
                        logout()
                else:
                    # 显示密码不一致的错误信息
                    st.error("两次输入的密码不一致")
            else:
                # 显示新密码未填写的警告信息
                st.warning("请检查新密码")
        else:
            # 显示原密码错误的错误信息
            st.error("原密码不正确")
    else:
        st.warning("原密码不能为空")

    # 记录用户密码修改操作及时间
    updateActionUser(st.session_state[K.userName], "密码修改", st.session_state[K.loginTime])


@st.fragment(run_every=0.2)
def local_camera_preview():
    cap = st.session_state.get(K.local_cap)
    frame = read_local_frame(cap)
    if frame is not None:
        st.session_state[K.portrait_current_frame] = frame
        st.image(frame, channels="BGR", width=400)


def get_users_portrait():
    st.subheader("录入人脸数据", divider="green")
    st.markdown(":red[仅限录入本人图像]")
    if st.session_state[K.userType] in ('admin', 'supervisor'):
        temp_userName, temp_userCName = [], []
        sql = """SELECT userName, userCName from users
                 WHERE StationCN = %s
                 ORDER BY userCName COLLATE utf8mb4_zh_0900_as_cs, ID"""
        rows = execute_sql(cur, sql, (st.session_state[K.StationCN],))
        for row in rows:
            temp_userName.append(row[0])
            temp_userCName.append(row[1])
        img_userCName = st.selectbox("请选择录入用户", temp_userCName)
        img_userName = temp_userName[temp_userCName.index(img_userCName)] if img_userCName else None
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
                    pic_file = save_local_frame(st.session_state.get(K.portrait_current_frame), img_userName)
                    if pic_file:
                        st.session_state[K.portrait_pic_file] = pic_file
                    else:
                        st.error("拍摄失败，请重试")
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
        else:
            ensure_dir(ID_PHOTOS)
            pic_file = f"{ID_PHOTOS}/{img_userName}_{int(time.time() * 1000)}.jpg"
            with open(pic_file, "wb") as f:
                f.write(img_file_buffer.getvalue())
        if pic_file and os.path.exists(pic_file):
            file_hash = get_file_sha256(pic_file)
            update_face_data(pic_file)
            sql = f"SELECT ID from users_face_data where userName = {img_userName} and file_hash = '{file_hash}'"
            if execute_sql(cur, sql):
                st.toast(f"{img_userCName} 人脸数据录入成功")
                updateActionUser(st.session_state[K.userName], f"录入{img_userCName}人脸数据", st.session_state[K.loginTime])
                st.session_state[K.portrait_pic_file] = None
            else:
                st.toast(f"{img_userCName} 未获取到人脸数据，请重拍")
        else:
            st.toast(f"{img_userCName} 人脸数据获取失败!")


def login_success(result, examType, login_area=None):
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
    st.session_state[K.debug] = bool(getParam("测试模式", st.session_state[K.StationCN]))
    st.session_state[K.clockType] = bool(getParam("时钟样式", st.session_state[K.StationCN]))
    st.session_state[K.curQues] = 0
    st.session_state[K.examChosen] = False
    st.session_state[K.delExam] = True
    st.session_state[K.tooltipColor] = "#ed872d"
    st.session_state[K.loginTime] = int(time.time())
    # 两种登录方式都必须初始化 examType，否则主界面会报 AttributeError
    if examType == "练习":
        st.session_state[K.examType] = "training"
        st.session_state[K.examName] = "练习题库"
        st.session_state[K.examRandom] = True
    elif examType == "考试":
        st.session_state[K.examType] = "exam"
        st.session_state[K.examRandom] = bool(getParam("考试题库每次随机生成", st.session_state[K.StationCN]))
    # 更新登录时间
    sql = f"UPDATE users set activeUser = 1, loginTime = {st.session_state[K.loginTime]}, activeTime_session = 0, actionUser = '空闲' where userName = {st.session_state[K.userName]}"
    execute_sql_and_commit(conn, cur, sql)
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
    st.set_page_config(
        page_title="ETest",
        page_icon=":open_book:",
        layout="wide",
    )
    st.rerun()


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
    #st.set_page_config(layout="centered")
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
        userID, userCName = [], []
        sql = "SELECT DISTINCT(StationCN) from users order by StationCN"
        rows = execute_sql(cur, sql)
        station_type = st.selectbox(label="请选择站点", options=[row[0] for row in rows], index=station_index)
        sql = """SELECT userName, userCName, StationCN from users
                 WHERE StationCN = %s
                 ORDER BY userCName COLLATE utf8mb4_zh_0900_as_cs, ID"""
        rows = execute_sql(cur, sql, (station_type,))
        for row in rows:
            userID.append(row[0])
            userCName.append(f'{row[1]}')
        query_userCName = st.selectbox("请选择用户", userCName, index=None)
        if query_userCName is not None:
            userName = userID[userCName.index(query_userCName)]
        else:
            userName = None

        # 只有选中用户且该用户存在人脸数据时，才允许选人脸识别
        if userName is not None:
            sql = f"SELECT Count(ID) from users_face_data where userName = {userName} and StationCN = '{station_type}'"
            face_rows = execute_sql(cur, sql)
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
                    # 验证用户密码
                    verifyUPW = verifyUserPW(userName, userPassword)
                    if not verifyUPW[0]:
                        st.error("登录失败, 请检查密码, 若忘记密码请联系管理员重置")
                    else:
                        userPassword = verifyUPW[1]
                        # 根据选择的模式类型执行不同的逻辑
                        if examType == "练习":
                            st.session_state[K.examType] = "training"
                            st.session_state[K.examName] = "练习题库"
                            sql = f"SELECT userName, userCName, userType, StationCN from users where userName = {userName} and userPassword = '{userPassword}'"
                        elif examType == "考试":
                            st.session_state[K.examType] = "exam"
                            sql = f"SELECT userName, userCName, userType, StationCN from users where userName = {userName} and userPassword = '{userPassword}' and activeUser = 0"
                        else:
                            sql = ""
                        result = execute_sql(cur, sql) if sql else None
                        if not result:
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


def logout():
    # 清除浏览器端的持久化登录 token
    ls_remove(LOGIN_TOKEN_KEY)
    try:
        # 更新用户状态为未激活，并更新会话时间
        sql = f"UPDATE users set activeUser = 0, activeTime = activeTime + activeTime_session, activeTime_session = 0 where userName = {st.session_state[K.userName]}"
        execute_sql_and_commit(conn, cur, sql)
        # 删除过时的表
        delOutdatedTable()

    finally:
        # 释放本地摄像头预览
        release_local_camera(st.session_state.get(K.local_cap))
        # 关闭游标
        cur.close()
        # 关闭数据库连接
        conn.close()

    # 清除会话状态，保留标记避免下次运行又从 token 自动登录
    for key in list(st.session_state.keys()):
        if key != 'skip_login_restore':
            del st.session_state[key]
    st.session_state[K.skip_login_restore] = True

    # 重新运行当前脚本
    st.rerun()


def login_record():
    sql = "INSERT INTO login_rec (userName, userCName, StationCN, login_date) VALUES (%s, %s, %s, %s)"
    execute_sql_and_commit(conn, cur, sql, (st.session_state[K.userName], st.session_state[K.userCName], st.session_state[K.StationCN], datetime.datetime.now()))


def aboutInfo():
    updatePyFileinfo()
    st.subheader("关于本软件", divider="rainbow")
    st.caption("软件作者：Simon Lau")
    st.subheader(":blue[Powered by Python and Streamlit]")
    cols_limit = 5
    module_pack = ['Python', 'MySQL', 'Streamlit', 'Pandas', 'Python-Docx', 'Openpyxl', 'Dlib', 'DeepSeek', '通义千问', 'Kimi']
    module_img = st.columns(cols_limit)
    for index, value in enumerate(module_pack):
        module_img[index % cols_limit].caption(value)
        module_img[index % cols_limit].image(f'{IMAGES}/logos/{value.replace(" ", "_").lower()}.png')
    display_pypi()
    if st.context.theme.type == 'dark':
        st.write("###### :violet[为了获得更好的使用体验, 请使用浅色主题]")
    sac.divider(align="center", color="gray")
    stars = sac.rate(label='Please give me a star if you like it!', align='start')
    if stars > 0:
        st.write(f"I feel {EMOJI[int(stars) - 1][1]} {EMOJI[int(stars) - 1][0]}")
    sql = f"UPDATE verinfo set pyMC = pyMC + 1 where pyFile = 'thumbs-up-stars' and pyLM = {stars}"
    execute_sql_and_commit(conn, cur, sql)
    updateActionUser(st.session_state[K.userName], "浏览[关于]信息", st.session_state[K.loginTime])


def display_pypi():
    db_type = 'MySQL'
    cols_limit = 5
    pypi = st.columns(cols_limit)
    badge_pack = ['streamlit', 'pandas', 'folium', 'python-docx', 'openpyxl', 'Pybadges']
    verinfo, verLM, likeCM = getAppVerInfo()
    app_version = f'{APP_VERSION}.{verinfo}'
    app_lm = time.strftime('%Y-%m-%d %H:%M', time.localtime(verLM))
    gen_badge(conn, cur, badge_pack, db_type, APPNAME_EN, app_version, app_lm)
    badge_pack = ['Python', db_type] + badge_pack

    for index, value in enumerate(badge_pack):
        pypi[index % cols_limit].image(f'{IMAGES}/badges/{value}-badge.svg')

    pypi[0].image(f'{IMAGES}/badges/{APPNAME_EN}-badge.svg')
    pypi[1].image(f'{IMAGES}/badges/{APPNAME_EN}-lm-badge.svg')
    pypi[2].image(f'{IMAGES}/badges/build-badge.svg')
    pypi[3].image(f'{IMAGES}/badges/github-commit-activity.svg')


def aboutLicense():
    st.subheader("License", divider="green")
    st.markdown(open(f"{LICENSE_FILE}", "r", encoding="utf-8").read())
    updateActionUser(st.session_state[K.userName], "浏览License信息", st.session_state[K.loginTime])


def actDelTable():
    for each in st.session_state.keys():
        if each.startswith("delStaticExamTable_"):
            if st.session_state[each]:
                each = each.replace("delStaticExamTable_", "")
                execute_sql_and_commit(conn, cur, sql=f"DROP TABLE IF EXISTS {each}")
                st.info(f"{each} 静态题库删除成功")


def delStaticExamTable():
    flagExistTable = False
    sql = ("SELECT TABLE_NAME FROM information_schema.TABLES "
           "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME LIKE %s")
    tempTable = execute_sql(cur, sql, ('exam_%',))
    if tempTable:
        st.subheader("删除静态题库", divider="red")
        for row in tempTable:
            if row[0].count("_") == 2:
                st.checkbox(f"{row[0]}", key=f"delStaticExamTable_{row[0]}")
                flagExistTable = True
    if flagExistTable:
        st.button("确认删除", on_click=actDelTable)
    else:
        st.info("暂无静态题库")


def resultExcel():
    # 设置子标题，并添加蓝色分割线
    st.subheader("试卷导出", divider="blue")
    # 初始化两个空列表，用于存储试卷结果
    examResultPack, examResultPack2 = [], []
    # 构造SQL查询语句，查询所有以"exam_final_"开头的表名
    sql = ("SELECT TABLE_NAME FROM information_schema.TABLES "
           "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME LIKE %s")
    # 执行SQL查询，获取结果
    tempTable = execute_sql(cur, sql, ('exam_final_%',))
    # 如果查询结果不为空
    if tempTable:
        for row in tempTable:
            # 将表名添加到examResultPack2列表中
            examResultPack2.append(row[0])
            # 提取表名中的用户信息部分
            tmp = row[0][:row[0].rfind("_")]
            tmp = tmp[tmp.rfind("_") + 1:]
            # 构造SQL查询语句，查询用户名
            sql = "SELECT userCName from users where userName = " + str(tmp)
            # 执行SQL查询，获取结果
            tempTable = execute_sql(cur, sql)
            # 如果查询结果不为空
            if tempTable:
                # 获取用户名，并替换表名中的用户信息部分，然后添加到examResultPack列表中
                tempUserCName = tempTable[0][0]
                examResultPack.append(row[0].replace("exam_final_", "").replace(tmp, tempUserCName))
            else:
                # 如果查询结果为空，则直接替换表名中的"exam_final_"部分，然后添加到examResultPack列表中
                examResultPack.append(row[0].replace("exam_final_", ""))
        # 使用st.selectbox创建一个下拉选择框，让用户选择试卷
        examResult = st.selectbox(" ", examResultPack, index=None, label_visibility="collapsed")

        # 如果用户选择了试卷
        if examResult:
            for index, value in enumerate(examResultPack):
                # 如果当前值等于用户选择的试卷名
                if value == examResult:
                    # 获取对应的表名，并跳出循环
                    examResult = examResultPack2[index]
                    break
            # 构造SQL查询语句，查询试卷内容
            sql = f"SELECT Question, qOption, qAnswer, qType, qAnalysis, userAnswer from {examResult} order by ID"
            # 执行SQL查询，获取结果
            rows = execute_sql(cur, sql)
            # 如果查询结果不为空
            if rows:
                # 将查询结果转换为DataFrame
                df = pd.DataFrame(rows)
                # 重命名列名
                df.columns = ["题目", "选项", "标准答案", "类型", "解析", "你的答案"]
                # 使用st.dataframe显示DataFrame
                st.dataframe(df)
    else:
        # 如果查询结果为空，则显示提示信息
        st.info("暂无试卷")


def examResulttoExcel():
    # 显示子标题
    st.subheader("考试成绩导出", divider="blue")

    # 初始化搜索选项列表
    searchOption = []

    # 构造SQL查询语句
    sql = f"SELECT ID, examName from examidd where StationCN = '{st.session_state[K.StationCN]}' order by ID"

    # 执行SQL查询并获取结果
    rows = execute_sql(cur, sql)

    # 遍历查询结果，将考试名称添加到搜索选项列表中
    for row in rows:
        searchOption.append(row[1])

    # 显示考试名称选择框
    searchExamName = st.selectbox("请选择考试场次", searchOption, index=None)

    # 显示查询类型选择框
    options = st.multiselect("查询类型", ["通过", "未通过"], default=["通过", "未通过"])

    # 如果选择了考试场次
    if searchExamName:
        # 显示导出按钮
        searchButton = st.button("导出为Excel文件", type="primary")

        # 如果点击了导出按钮且选择了考试场次
        if searchButton and searchExamName:
            # 如果选择了查询类型
            if options:
                # 构造SQL查询语句
                sql = f"SELECT ID, userName, userCName, examScore, examDate, examPass from examresult where examName = '{searchExamName}' and ("

                # 遍历查询类型，构造SQL查询条件
                for each in options:
                    if each == "通过":
                        sql = sql + " examPass = 1 or "
                    elif each == "未通过":
                        sql = sql + " examPass = 0 or "

                # 去除SQL语句末尾的“ or ”
                if sql.endswith(" or "):
                    sql = sql[:-4] + ") order by ID"

                # 执行SQL查询并获取结果
                rows = execute_sql(cur, sql)

                # 构造输出文件名
                ensure_dir(EXAM_RESULT)
                outputFile = f"{EXAM_RESULT}/{searchExamName}_{time.strftime('%Y%m%d%H%M%S', time.localtime(int(time.time())))}.xlsx"

                # 如果文件已存在，则删除
                if os.path.exists(outputFile):
                    os.remove(outputFile)

                # 创建Excel工作簿和工作表
                workbook = Workbook(outputFile)
                worksheet = workbook.add_worksheet(f"{searchExamName}考试成绩")

                # 设置表头
                title = ["ID", "编码", "姓名", "成绩", "考试时间", "考试结果"]
                for index, value in enumerate(title):
                    worksheet.write(0, index, value)

                # 设置行计数器
                k = 1

                # 遍历查询结果，写入Excel表格
                for i, row in enumerate(rows):
                    for j, value in enumerate(row):
                        if j == 0:
                            value = k
                        elif j == 4:
                            value = time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(int(value)))
                        elif j == 5:
                            value = "通过" if value == 1 else "未通过"
                        worksheet.write(i + 1, j, value)
                    k = k + 1

                # 关闭工作簿
                workbook.close()

                # 如果文件存在
                if os.path.exists(outputFile):
                    # 读取文件内容
                    with open(outputFile, "rb") as file:
                        content = file.read()
                    file.close()

                    # 显示下载按钮
                    buttonDL = st.download_button("点击下载", content, file_name=f"考试成绩_{outputFile[outputFile.rfind('/') + 1:]}", icon=":material/download:", type="secondary")

                    # 显示成功消息
                    st.success(f":green[[{searchExamName}]] :gray[考试成绩成功导出至程序目录下] :orange[{outputFile[2:]}]")

                    # 如果点击了下载按钮
                    if buttonDL:
                        st.toast("文件已下载至你的默认目录")
                        updateKeyAction("导出考试成绩")
                else:
                    # 显示错误消息
                    st.error(f":red[[{searchExamName}]] 考试成绩导出失败")


def add_page_number(paragraph):
    paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER

    run = paragraph.add_run()

    # 插入 "第 "
    run.add_text("第 ")
    # 插入 PAGE 字段
    _new_page_field(run, "PAGE")
    run.add_text(" 页 / 共 ")
    # 插入 NUMPAGES 字段
    _new_page_field(run, "NUMPAGES")
    run.add_text(" 页")


def _new_page_field(run, field_code):
    """
    插入 PAGE 或 NUMPAGES 字段到指定 run 中
    :param run: 要插入的 run 对象
    :param field_code: 'PAGE' 或 'NUMPAGES'
    """
    # 创建 fldSimple 元素
    fld_elm = OxmlElement('w:fldSimple')
    # 设置属性
    fld_elm.set(qn('w:instr'), f'{field_code} \\* MERGEFORMAT')
    # 添加到 run
    run._r.append(fld_elm)


def questoWord():
    allType, stationCName, chapterNamePack, outChapterName = [], [], [], []
    st.subheader("题库导出", divider="blue")
    sql = f"SELECT paramName, param from setup_{st.session_state[K.StationCN]} where paramType = 'questype'"
    rows = execute_sql(cur, sql)
    for row in rows:
        allType.append(row[0])
    quesTable = st.selectbox("请选择功能类型", ("站室题库", "公共题库", "试卷", "错题集", "关注题集"), index=None)
    quesType = st.multiselect("题型", allType, default=allType)
    stationCN, headerExamName = "全站", ""
    if quesTable == "站室题库" or quesTable == "错题集" or quesTable == "关注题集":
        stationCName = getStationCNALL(flagALL=True)
        stationCN = st.select_slider("站室", stationCName, value=st.session_state[K.StationCN])
    elif quesTable == "试卷":
        headerExamName = st.text_input("请设置试卷名称", max_chars=20, help="文件抬头显示的试卷名称, 不填则使用默认名称")
        if K.examFinalTable in st.session_state:
            stationCN = st.session_state[K.StationCN]
            st.write("📢:red[试卷题库如果导出文件中不包含设置的题型, 请按如下提示操作, 其他类型题库没有此限制.]")
            step = sac.steps(
                items=[
                    sac.StepsItem(title='参数设置'),
                    sac.StepsItem(title='题型设置'),
                    sac.StepsItem(title='重新生成题库'),
                    sac.StepsItem(title='试卷导出'),
                ], index=None, return_index=True
            )
            if step is not None:
                st.image(f"{IMAGES}/help/OutputFile{step}.png", caption=f"操作步骤{step + 1}", alt=f"操作步骤{step + 1}示意图")
        else:
            st.info("请先生成题库")
            quesTable = ""
    if stationCN != "全站" and quesTable == "站室题库":
        sql = f"SELECT chapterName from questionaff where StationCN = '{stationCN}' and chapterName <> '公共题库' and chapterName <> '错题集' and chapterName <> '关注题集' order by ID"
        rows = execute_sql(cur, sql)
        for row in rows:
            chapterNamePack.append(row[0])
        outChapterName = st.multiselect("章节", chapterNamePack, default=chapterNamePack)
    st.toggle("复核模式", value=False, key="sac_recheck")
    if st.session_state[K.sac_recheck]:
        st.toggle("附加答题解析", value=False, key="sac_Analysis")
    else:
        if K.sac_Analysis not in st.session_state:
            st.session_state[K.sac_Analysis] = False
    if quesTable and quesType:
        buttonSubmit = st.button("导出为Word文件", type="primary")
        if buttonSubmit:
            if quesTable == "站室题库":
                tablename = "questions"
            elif quesTable == "公共题库":
                tablename = "commquestions"
            elif quesTable == "试卷":
                tablename = st.session_state[K.examFinalTable]
            elif quesTable == "错题集":
                tablename = "morepractise"
            elif quesTable == "关注题集":
                tablename = "favques"
            else:
                tablename = ""
            headerFS = getParam("抬头字体大小", st.session_state[K.StationCN])
            titleFS = getParam("题型字体大小", st.session_state[K.StationCN])
            quesFS = getParam("题目字体大小", st.session_state[K.StationCN])
            optionFS = getParam("选项字体大小", st.session_state[K.StationCN])
            answerFS = getParam("复核信息字体大小", st.session_state[K.StationCN])
            quesDOC = Document()
            quesDOC.styles["Normal"].font.name = "Microsoft YaHei"
            quesDOC.styles["Normal"]._element.rPr.rFonts.set(qn("w:eastAsia"), "Microsoft YaHei")
            option, radioOption = ["A", "B", "C", "D", "E", "F", "G", "H"], ["正确", "错误"]
            blank = f"({' ' * 20})"
            pHeader = quesDOC.add_paragraph()
            pHeader.alignment = WD_ALIGN_PARAGRAPH.CENTER
            textHeader = pHeader.add_run(f"{st.session_state[K.StationCN]} {headerExamName} {quesTable}", 0)
            #textHeader.font.name = "Microsoft YaHei"
            #textHeader.element.rPr.rFonts.set(qn("w:eastAsia"), "Microsoft YaHei")
            textHeader.font.size = Pt(headerFS)
            textHeader.font.bold = True
            textHeader.font.color.rgb = RGBColor(40, 106, 205)
            if quesTable == "试卷" and not st.session_state[K.sac_recheck] and not st.session_state[K.sac_Analysis]:
                pScore = quesDOC.add_paragraph()
                pScore.alignment = WD_ALIGN_PARAGRAPH.CENTER
                textScore = pScore.add_run("姓名:  _________                       分数:  _________", 0)
                textScore.font.size = Pt(optionFS)
                textScore.font.bold = True
            for each in quesType:
                if stationCN == "全站" or quesTable == "试卷":
                    sql = f"SELECT Question, qOption, qAnswer, qType, ID, SourceType, qAnalysis from {tablename} where qType = '{each}' order by ID"
                else:
                    if quesTable != "站室题库" and quesTable != "公共题库":
                        sql = f"SELECT Question, qOption, qAnswer, qType, ID, SourceType, qAnalysis from {tablename} where qType = '{each}' and StationCN = '{stationCN}' order by ID"
                    elif quesTable == "站室题库":
                        if outChapterName:
                            sql = f"SELECT Question, qOption, qAnswer, qType, ID, SourceType, qAnalysis from {tablename} where qType = '{each}' and StationCN = '{stationCN}' and (chapterName = "
                            for each5 in outChapterName:
                                sql += f"'{each5}' or chapterName = "
                            sql = sql[:-18] + ") order by chapterName, ID"
                        else:
                            sql = f"SELECT Question, qOption, qAnswer, qType, ID, SourceType, qAnalysis from {tablename} where qType = '{each}' and StationCN = '{stationCN}' order by chapterName, ID"
                rows = execute_sql(cur, sql)
                #st.write(f"{each} 共 {len(rows)}")
                i = 1
                if rows:
                    pTitle = quesDOC.add_paragraph()
                    textTitle = pTitle.add_run(f"{each}", 0)
                    #textTitle.font.name = "Microsoft YaHei"
                    #textTitle.element.rPr.rFonts.set(qn("w:eastAsia"), "Microsoft YaHei")
                    textTitle.font.size = Pt(titleFS)
                    textTitle.bold = True
                    for row in rows:
                        tmp, answer, qa, aa = "", "", [], []
                        pQues = quesDOC.add_paragraph()
                        if each == "填空题":
                            textQues = pQues.add_run(f"第{i}题   {row[0].replace('()', blank).replace('（）', blank)}", 0)
                        else:
                            textQues = pQues.add_run(f"第{i}题   {row[0]}   ({' ' * 8})", 0)
                        #textQues.font.name = "Microsoft YaHei"
                        #textQues.element.rPr.rFonts.set(qn("w:eastAsia"), "Microsoft YaHei")
                        #if st.session_state[K.sac_recheck] and row[5] == "AI-LLM":
                        #textQues.font.color.rgb = RGBColor(155, 17, 30)
                        textQues.font.size = Pt(quesFS)
                        aa = row[2].replace("；", ";").split(";")
                        pOption = None
                        if each != "填空题" and each != "判断题":
                            pOption = quesDOC.add_paragraph()
                        if each == "单选题" or each == "多选题":
                            qa = row[1].replace("；", ";").split(";")
                            for each2 in qa:
                                tmp = tmp + f"{option[qa.index(each2)]}. {each2}{' ' * 8}"
                            textOption = pOption.add_run(tmp)
                            textOption.font.size = Pt(optionFS)
                        elif each == "判断题":
                            pass
                            #textOption = pOption.add_run(f"A. 正确{' ' * 15}B. 错误{' ' * 15}")
                            #textOption.font.size = Pt(optionFS)
                        #textOption.font.name = "Microsoft YaHei"
                        #textOption.element.rPr.rFonts.set(qn("w:eastAsia"), "Microsoft YaHei")
                        #textOption.italic = True
                        if st.session_state[K.sac_recheck]:
                            if each == "单选题" or each == "多选题":
                                for each3 in aa:
                                    answer = answer + f"{option[int(each3)]}" + ", "
                            elif each == "判断题":
                                answer = radioOption[int(aa[0]) ^ 1]
                            elif each == "填空题":
                                for index, value in enumerate(aa):
                                    answer = answer + f"{chr(49 + index)}.  [{value}]" + " "
                            if answer.endswith(", "):
                                answer = answer[:-2]
                            elif answer.endswith(" "):
                                answer = answer[:-1]
                            pAnswer = quesDOC.add_paragraph()
                            textAnswer = pAnswer.add_run(f"复核模式 ID: {row[4]} 正确答案: {answer}")
                            textAnswer.font.size = Pt(answerFS)
                            textAnswer.font.bold = True
                            textAnswer.font.color.rgb = RGBColor(155, 17, 30)
                            if stationCN != "全站":
                                sql = f"SELECT chapterName from questions where Question = '{row[0]}'"
                            else:
                                sql = f"SELECT chapterName from questions where Question = '{row[0]}' and StationCN = '{stationCN}'"
                            tempTable = execute_sql(cur, sql)
                            if tempTable:
                                fhQT = tempTable[0][0]
                            else:
                                sql = f"SELECT ID from commquestions where Question = '{row[0]}'"
                                if execute_sql(cur, sql):
                                    fhQT = "公共题库"
                                else:
                                    fhQT = "未知"
                            pSource = quesDOC.add_paragraph()
                            if not row[5].startswith("AI-LLM"):
                                textSource = pSource.add_run(f"试题来源: [{stationCN}] 章节名称: [{fhQT}] 试题生成类别: [{row[5]}]")
                            else:
                                textSource = pSource.add_run(f"请特别注意 试题来源: [{stationCN}] 章节名称: [{fhQT}] 试题生成类别: [{row[5]}]")
                            textSource.font.bold = True
                            textSource.font.size = Pt(answerFS)
                            if row[5].startswith("AI-LLM"):
                                textSource.font.color.rgb = RGBColor(155, 17, 30)
                                textSource.font.underline = True
                            #textSource.font.italic = True
                            if st.session_state[K.sac_Analysis] and row[6] != "":
                                pAnalysis = quesDOC.add_paragraph()
                                if not row[5].startswith("AI-LLM"):
                                    textAnalysis = pAnalysis.add_run(f"人工解析: [{row[6].replace(':red', '').replace('[', '').replace(']', '').replace('**', '')}]")
                                else:
                                    textAnalysis = pAnalysis.add_run(f"请特别注意 A.I.解析: [{row[6].replace('**', '')}]")
                                textAnalysis.font.bold = True
                                textAnalysis.font.size = Pt(answerFS)
                                textAnalysis.font.color.rgb = RGBColor(79, 66, 181)
                                #textAnalysis.font.underline = True
                                #textAnalysis.font.italic = True
                        i += 1
            # 加入页码
            footer = quesDOC.sections[0].footer
            paragraph = footer.paragraphs[0] if footer.paragraphs else footer.add_paragraph()
            add_page_number(paragraph)
            header = quesDOC.sections[0].header.paragraphs[0]
            header.text = f"{stationCN}\t\t{quesTable}"
            header.style = quesDOC.styles["Header"]
            if headerExamName != "":
                if st.session_state[K.sac_recheck]:
                    outputFile = f"{QUES_DOC}/{stationCN}-{headerExamName}-{quesTable}-带审核信息_{time.strftime('%Y%m%d%H%M%S', time.localtime(int(time.time())))}.docx"
                else:
                    outputFile = f"{QUES_DOC}/{stationCN}-{headerExamName}-{quesTable}_{time.strftime('%Y%m%d%H%M%S', time.localtime(int(time.time())))}.docx"
            else:
                if st.session_state[K.sac_recheck]:
                    outputFile = f"{QUES_DOC}/{stationCN}-{quesTable}-带审核信息_{time.strftime('%Y%m%d%H%M%S', time.localtime(int(time.time())))}.docx"
                else:
                    outputFile = f"{QUES_DOC}/{stationCN}-{quesTable}_{time.strftime('%Y%m%d%H%M%S', time.localtime(int(time.time())))}.docx"
            ensure_dir(QUES_DOC)
            if os.path.exists(outputFile):
                os.remove(outputFile)
            quesDOC.save(outputFile)
            if os.path.exists(outputFile):
                if os.path.exists(outputFile):
                    with open(outputFile, "rb") as file:
                        content = file.read()
                    file.close()
                    buttonDL = st.download_button("点击下载", content, file_name=outputFile[outputFile.rfind("/") + 1:], icon=":material/download:", type="secondary")
                    st.success(f":green[[{quesTable}]] :gray[题库成功导出至程序目录下] :orange[{outputFile[2:]}]")
                    if buttonDL:
                        st.toast("文件已下载至你的默认目录")
            else:
                st.error(f":red[[{quesTable}]] 题库导出失败")


def dboutput():
    bc = sac.segmented(
        items=[
            sac.SegmentedItem(label="题库导出(Word格式)", icon="database-down"),
            #sac.SegmentedItem(label="试卷导出(DF格式)", icon="journal-arrow-down"),
            sac.SegmentedItem(label="考试成绩导出(Excel格式)", icon="layout-text-sidebar-reverse"),
        ], color="green", align="center"
    )
    if bc == "题库导出(Word格式)":
        questoWord()
    elif bc == "试卷导出(DF格式)":
        resultExcel()
    elif bc == "考试成绩导出(Excel格式)":
        examResulttoExcel()
    if bc is not None:
        updateActionUser(st.session_state[K.userName], bc, st.session_state[K.loginTime])


def dbBackup():
    st.subheader(":orange[数据库加密备份]", divider="violet")
    st.caption("备份数据库并加密保存到程序目录，备份密码加密存储于 aikeys 表，主密钥保存在本地 .key.salt")
    updateActionUser(st.session_state[K.userName], "数据库备份", st.session_state[K.loginTime])

    if st.button("立即备份", type="primary", icon=":material/download:"):
        try:
            with st.spinner("正在备份并加密..."):
                enc_path, enc_name = db_tool.do_backup()
            st.session_state[K.db_backup_path] = enc_path
            st.session_state[K.db_backup_name] = enc_name
            st.success(f"备份完成：{enc_name}")
        except Exception as e:
            st.error(f"备份失败：{e}")

    if K.db_backup_path in st.session_state:
        p = st.session_state[K.db_backup_path]
        if p.exists():
            with open(p, "rb") as f:
                st.download_button(
                    "下载最新备份",
                    data=f,
                    file_name=st.session_state[K.db_backup_name],
                    mime="application/octet-stream",
                    icon=":material/download:",
                )

    st.divider()
    st.markdown("**历史备份**")
    backups = sorted(db_tool.BACKUP_DIR.glob("ETest-MySQL_Backup_*.sql.enc"),
                     key=lambda x: x.stat().st_mtime, reverse=True)
    if backups:
        for b in backups[:10]:
            st.text(f"{b.name}  ({b.stat().st_size / 1024:.0f} KB)")
    else:
        st.info("暂无备份文件")


def actDelExamTable():
    for each in st.session_state.keys():
        if each.startswith("delExamTable_"):
            if st.session_state[each]:
                each = each.replace("delExamTable_", "")
                execute_sql_and_commit(conn, cur, sql=f"DROP TABLE IF EXISTS {each}")
                st.info(f"{each} 试卷删除成功")


def delExamTable():
    flagExistTable = False
    sql = ("SELECT TABLE_NAME FROM information_schema.TABLES "
           "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME LIKE %s")
    tempTable = execute_sql(cur, sql, ('exam_%',))
    if tempTable:
        st.subheader("删除试卷", divider="red")
        for row in tempTable:
            if row[0].count("_") == 3 or row[0].count("_") == 4:
                st.checkbox(f"{row[0]}", key=f"delExamTable_{row[0]}")
                flagExistTable = True
    if flagExistTable:
        if st.session_state[K.userType] == "supervisor":
            if st.session_state[K.delExam]:
                st.button("确认删除", on_click=actDelExamTable)
            else:
                st.error("试卷正在使用, 无法删除, 请先完成考试或练习后删除")
        else:
            st.error("仅Supervisor可进行此操作")
    else:
        st.info("暂无试卷")


def dbinputSubmit(tarTable, orgTable):
    tmpTable, sql, maxcol = "", "", 0

    # 根据目标表名设置不同的表名和SQL语句
    if tarTable == "站室题库":
        tablename = "questions"
        sql = f"INSERT INTO {tablename}(Question, qOption, qAnswer, qType, qAnalysis, StationCN, chapterName) VALUES (%s, %s, %s, %s, %s, %s, %s)"
        maxcol = 7
    elif tarTable == "公共题库":
        tablename = "commquestions"
        sql = f"INSERT INTO {tablename}(Question, qOption, qAnswer, qType, qAnalysis) VALUES (%s, %s, %s, %s, %s)"
        maxcol = 5

    # 如果SQL语句不为空，则执行以下操作
    if sql != "":
        st.spinner(f"正在向 [{tarTable}] 导入题库...")
        sql2 = f"SELECT Max(ID) from {tablename}"
        maxid = execute_sql(cur, sql2)[0][0]
        if maxid is None:
            maxid = 0

        # 遍历源表列表
        for each in orgTable:
            # 加载Excel文件
            listinsheet = openpyxl.load_workbook(f"{INPUT_QUES}/{each}.xlsx")
            datainlist = listinsheet.active

            # 遍历Excel文件中的每一行数据
            for row in datainlist.iter_rows(min_row=2, max_col=maxcol, max_row=datainlist.max_row):
                singleQues = [cell.value for cell in row]
                if singleQues[0] is not None:
                    cur.execute(sql, tuple(singleQues))
                    conn.commit()

            # 关闭Excel文件
            listinsheet.close()

            # 拼接已处理的文件名
            tmpTable = tmpTable + each + ", "

        # 更新数据库中的空字段
        sql = f"UPDATE {tablename} set qOption = '' where qOption is Null"
        execute_sql_and_commit(conn, cur, sql)
        sql = f"UPDATE {tablename} set qAnalysis = '' where qAnalysis is Null"
        execute_sql_and_commit(conn, cur, sql)
        sql = f"UPDATE {tablename} set SourceType = '人工' where SourceType is Null"
        execute_sql_and_commit(conn, cur, sql)

        # 替换分号
        sql = f"UPDATE {tablename} set qOption = replace(qOption, '；', ';'), qAnswer = replace(qAnswer, '；', ';') where (qOption like '%；%' or qAnswer like '%；%') and (qType = '单选题' or qType = '多选题' or qType = '填空题')"
        execute_sql_and_commit(conn, cur, sql)

        # 更新题型
        sql = f"UPDATE {tablename} set qType = '单选题' where qType = '选择题' and ID > {maxid}"
        execute_sql_and_commit(conn, cur, sql)

        # 查询新添加的题目
        sql = f"SELECT ID, qOption, qAnswer, qType, Question from {tablename} where ID > {maxid} and (qType = '单选题' or qType = '多选题' or qType = '判断题')"
        rows = execute_sql(cur, sql)

        # 遍历查询结果，检查选项和答案序号是否相符
        for row in rows:
            sql = ""
            if row[3] == "单选题" or row[3] == "多选题":
                for each in row[2].split(";"):
                    if int(each) < 0 or int(each) >= len(row[1].split(";")) or len(row[1].split(";")) > 8:
                        sql = f"DELETE from {tablename} where ID = {row[0]}"
            elif row[3] == "判断题":
                if int(row[2]) < 0 or int(row[2]) > 1:
                    sql = f"DELETE from {tablename} where ID = {row[0]}"

            # 如果SQL语句不为空，则执行删除操作并显示警告
            if sql != "":
                execute_sql_and_commit(conn, cur, sql)
                st.warning(f"试题: [{row[4]}] 题型: [{row[3]}] 选项: [{row[1]}] 答案: [{row[2]}] 因为选项及答案序号不相符, 没有导入")

        # 插入章节信息
        sql = "INSERT INTO questionaff(chapterName, StationCN, chapterRatio, examChapterRatio) SELECT DISTINCT chapterName, StationCN, 5, 5 FROM questions"
        execute_sql_and_commit(conn, cur, sql)

        # 清除临时表
        ClearTables()

        # 显示成功信息
        st.success(f":green[{tmpTable[:-2]}.xlsx] 向 :red[{tarTable}] :gray[导入成功]")

        # 更新操作日志
        updateKeyAction(f"Excel文件导入试题至{tarTable}")


def dbinput():
    # 初始化输入选项列表
    inputOption = []

    # 从Streamlit获取用户选择的目标表
    targetTable = st.radio("导入至:", ("站室题库", "公共题库"), index=0, horizontal=True)

    # 从Streamlit获取用户选择的输入类型
    inputType = st.radio("文件来源:", ("服务器中文件", "上传文件"), index=0, horizontal=True)

    if targetTable:
        # 如果用户选择了“服务器中文件”作为输入类型
        if inputType == "服务器中文件":
            # 遍历f"{INPUT_QUES}"目录下的所有文件和文件夹
            for root, dirs, files in os.walk(f"{INPUT_QUES}"):
                for file in files:
                    # 判断文件是否为.xlsx格式，且文件名中包含目标表名和站点名，且不是临时文件
                    if os.path.splitext(file)[1].lower() == '.xlsx' and f"{st.session_state[K.StationCN]}_{targetTable}" in os.path.splitext(file)[0] and not os.path.splitext(file)[0].startswith("~$"):
                        # 将符合条件的文件名添加到输入选项列表中
                        inputOption.append(os.path.splitext(file)[0])

            if inputOption:
                # 如果存在可导入的文件，则显示文件选择框
                orgTable = st.multiselect("请选择导入文件", inputOption, default=None)
                if orgTable:
                    # 如果用户选择了文件，则显示导入按钮，并绑定点击事件
                    st.button("导入", on_click=dbinputSubmit, args=(targetTable, orgTable))
                else:
                    # 如果用户未选择文件，则显示提示信息
                    st.info("请选择要导入的文件")
            else:
                # 如果没有可导入的文件，则显示提示信息
                st.info("没有可导入的本站文件")

        # 如果用户选择了“上传文件”作为输入类型
        elif inputType == "上传文件":
            # 从Streamlit获取用户上传的文件
            uploaded_file = st.file_uploader("**请选择Excel文件**", type=["xlsx"])
            if uploaded_file is not None:
                # 读取文件内容
                bytes_data = uploaded_file.getvalue()
                # 生成上传文件的保存路径
                ensure_dir(INPUT_QUES)
                outFile = f"{INPUT_QUES}/{st.session_state[K.StationCN]}_{targetTable}_用户上传_{time.strftime('%Y%m%d%H%M%S', time.localtime(int(time.time())))}.xlsx"
                # 如果文件已存在，则删除旧文件
                if os.path.exists(outFile):
                    os.remove(outFile)
                # 将文件内容写入新文件
                with open(outFile, 'wb') as output_file:
                    output_file.write(bytes_data)
                # 如果文件成功保存，则调用dbinputSubmit函数进行导入
                if os.path.exists(outFile):
                    dbinputSubmit(targetTable, [outFile[12:-5]])
    else:
        # 如果用户未选择目标表，则显示提示信息
        st.write("请选择要导入的题库")


def dbfunc():
    if st.session_state[K.debug] and int(st.session_state[K.userName]) < 10:
        bc = sac.segmented(
            items=[
                sac.SegmentedItem(label="A.I.出题", icon="robot"),
                sac.SegmentedItem(label="题库导入", icon="database-up"),
                #sac.SegmentedItem(label="Word文件导入", icon="text-wrap"),
                sac.SegmentedItem(label="删除试卷", icon="trash3"),
                sac.SegmentedItem(label="删除静态题库", icon="trash3"),
                #sac.SegmentedItem(label="删除用户上传文件", icon="trash3"),
                sac.SegmentedItem(label="错题集重置", icon="journal-x"),
            ], align="center", color="red"
        )
    else:
        bc = sac.segmented(
            items=[
                sac.SegmentedItem(label="A.I.出题", icon="robot"),
                sac.SegmentedItem(label="题库导入", icon="database-up"),
                sac.SegmentedItem(label="删除试卷", icon="trash3"),
                sac.SegmentedItem(label="删除静态题库", icon="trash3"),
                #sac.SegmentedItem(label="删除用户上传文件", icon="trash3"),
            ], align="center", color="red"
        )
    if bc == "A.I.出题":
        AIGenerQues()
    elif bc == "题库导入":
        dbinput()
    elif bc == "Word文件导入":
        inputWord()
    elif bc == "删除试卷":
        delExamTable()
    elif bc == "删除静态题库":
        delStaticExamTable()
    elif bc == "删除用户上传文件":
        delUserUploadFiles()
    if bc is not None:
        updateActionUser(st.session_state[K.userName], bc, st.session_state[K.loginTime])


def delUserUploadFiles():
    flagDelUserFiles = False
    for root, dirs, files in os.walk(f"{INPUT_QUES}"):
        for file in files:
            if os.path.splitext(file)[1].lower() == '.xlsx' and "_用户上传_" in os.path.splitext(file)[0]:
                st.checkbox(os.path.splitext(file)[0], value=False, key=f"delUserFiles_{os.path.splitext(file)[0]}")
                flagDelUserFiles = True
    if flagDelUserFiles:
        buttonDel = st.button("删除", type="primary")
        if buttonDel:
            st.button("确认删除", type="secondary", on_click=actionDelUserUploadFiles)
    else:
        st.info("没有用户上传文件")


def actionDelUserUploadFiles():
    for key in st.session_state.keys():
        if key.startswith("delUserFiles_"):
            if st.session_state[key]:
                os.remove(f"{INPUT_QUES}/{key.replace('delUserFiles_', '')}.xlsx")
            del st.session_state[key]
    st.success("所选文件已经删除")
    updateKeyAction("删除用户上传文件")


def resetActiveUser():
    sql = f"UPDATE users set activeUser = 0 where userName <> {st.session_state[K.userName]}"
    execute_sql_and_commit(conn, cur, sql)
    st.success("已重置所有用户状态")
    updateKeyAction("重置所有用户状态")


def inputWord():
    #doc = Document(f"{QUES_REFER}/2023年全国特种设备作业人员考试题库附答案.docx")
    doc = Document(f"{QUES_REFER}/2023年特种设备作业安全管理人员证考试题库(通用版).docx")
    chapter = "特种设备安全管理员"
    #title_rule = re.compile("\\d+、")
    #title_rule = re.compile("\\d+.")
    option_rule = re.compile("\\w+、")
    ques, qAnswer, temp2, generQuesCount, qType = "", "", "", 0, ""
    if st.session_state[K.debug]:
        os.system("cls")
    st.spinner("正在导入Word文件...")
    for i, paragraph in enumerate(doc.paragraphs[:]):
        line = paragraph.text.replace('\n', '').replace('\r', '').replace("（", "(").replace("）", ")").strip()
        if line:
            #if title_rule.search(line):
            if line[:7].find(".") != -1:
                if temp2.endswith(";"):
                    temp2 = temp2[:-1]
                    qOption = temp2
                    temp2 = ""
                if ques != "" and qAnswer != "" and qOption != "":
                    if qOption.find("正确;错误") != -1:
                        qType = "判断题"
                        qAnswer = int(qAnswer) ^ 1
                        qOption = ""
                    elif len(qAnswer) == 1:
                        qType = "单选题"
                    elif len(qAnswer) > 1:
                        qType = "多选题"
                    if st.session_state[K.debug]:
                        print(f"Record: Q: {ques} T: {qType} O: {qOption} A: {qAnswer}")
                    sql = f"SELECT ID from questions where Question = '{ques}' and qType = '{qType}' and StationCN = '{st.session_state[K.StationCN]}' and chapterName = '{chapter}'"
                    if not execute_sql(cur, sql):
                        sql = f"INSERT INTO questions(Question, qOption, qAnswer, qType, StationCN, chapterName, SourceType) VALUES ('{ques}', '{qOption}', '{qAnswer}', '{qType}', '{st.session_state[K.StationCN]}', '{chapter}', '人工')"
                        execute_sql_and_commit(conn, cur, sql)
                        generQuesCount += 1
                    ques, qAnswer, qOption = "", "", ""
                if st.session_state[K.debug]:
                    print(f"Ques:{line}")
                if line[:7].find("、") != -1:
                    ques = line[line.find("、") + 1:]
                elif line[:7].find(".") != -1:
                    ques = line[line.find(".") + 1:]
                if ques.startswith("."):
                    ques = ques[1:]
                qAnswer = ""
                while True:
                    b1 = line.find('(')
                    b2 = line.find(')')
                    if b1 != -1 and b2 != -1 and line[b1 + 1:b1 + 2] in ["A", "B", "C", "D", "E", "F"]:
                        temp = line[b1 + 1:b2]
                        ques = ques.replace(temp, " " * len(temp))
                        temp = temp.replace("、", "")
                        for each in temp:
                            qAnswer = qAnswer + str(ord(each) - 65) + ";"
                        line = line[b2 + 1:]
                    else:
                        break
                if qAnswer.endswith(";"):
                    qAnswer = qAnswer[:-1]
            elif option_rule.search(line):
                if st.session_state[K.debug]:
                    print(f"{line}")
                temp2 = temp2 + line[2:] + ";"
            elif line.find("正确答案：") != -1:
                if st.session_state[K.debug]:
                    print(line)
                temp = line[line.find("正确答案：") + 5:]
                for each in temp:
                    qAnswer = qAnswer + str(ord(each) - 65) + ";"
                if qAnswer.endswith(";"):
                    qAnswer = qAnswer[:-1]
        else:
            continue
    ClearTables()
    st.success(f"共生成{generQuesCount}道试题")
    updateKeyAction("导入试题")


def AIGenerQues():
    quesPack, chars, chapterPack, dynaQuesType, generQuesCount = [], ["A", "B", "C", "D", "E", "F", "G", "H"], [], ["单选题", "多选题", "判断题", "填空题"], 0
    StationCNPack, chosenStationCN = [], st.session_state[K.StationCN]
    temp = f"{st.session_state[K.StationCN]}-站室题库现有: "
    for each in dynaQuesType:
        sql = f"SELECT Count(ID) from questions where qType = '{each}' and StationCN = '{st.session_state[K.StationCN]}'"
        qCount = execute_sql(cur, sql)[0][0]
        temp = temp + ":red[" + each + "]: " + str(qCount) + "道 "
    temp = temp + "\n\n公共题库现有: "
    for each in dynaQuesType:
        sql = f"SELECT Count(ID) from commquestions where qType = '{each}'"
        qCount = execute_sql(cur, sql)[0][0]
        temp = temp + ":red[" + each + "]: " + str(qCount) + "道 "
    temp = temp.strip()
    st.caption(temp)
    table = st.radio(label="请选择要生成的题库", options=("站室题库", "公共题库"), horizontal=True, index=None)
    if table and table != "公共题库":
        sql = "SELECT Station from stations order by ID"
        rows = execute_sql(cur, sql)
        for row in rows:
            StationCNPack.append(row[0])
        chosenStationCN = st.select_slider("请选择要导入的站室", options=StationCNPack, value=st.session_state[K.StationCN])
        col1, col2 = st.columns(2)
        sql = f"SELECT chapterName from questionaff where StationCN = '{chosenStationCN}' and chapterName <> '公共题库' and chapterName <> '错题集' and chapterName <> '关注题集'"
        rows = execute_sql(cur, sql)
        for row in rows:
            chapterPack.append(row[0])
        with col1:
            chapter = st.selectbox(label="请选择章节", options=chapterPack, index=None)
        with col2:
            textChapter = st.text_input("请输入新章节名称", value="", placeholder="添加新的章节")
            textChapter = textChapter.strip()
    elif table == "公共题库":
        chapter, textChapter = "", ""
    refSource = st.radio("参考资料来源", ("输入参考资料", "上传Word文档"), horizontal=True, key="ai_ref_source")
    chunks = []
    if refSource == "输入参考资料":
        quesRefer = st.text_area("请输入参考资料", key="ai_ref_text")
        if quesRefer.strip():
            chunks = [quesRefer.strip()]
    else:
        uploaded = st.file_uploader("上传Word文档", type=["docx"], key="ai_ref_word")
        if uploaded is not None:
            signature = (uploaded.name, uploaded.size)
            if st.session_state.get(K.ai_word_signature) != signature:
                save_dir = f"{QUES_REFER}"
                os.makedirs(save_dir, exist_ok=True)
                wordPath = os.path.join(save_dir, f"{int(time.time())}_{uploaded.name}")
                with open(wordPath, "wb") as f:
                    f.write(uploaded.getvalue())
                try:
                    wordText = regFunc.extract_docx_text(wordPath)
                except Exception as e:
                    st.error(f"Word解析失败: {e}")
                    wordText = ""
                st.session_state[K.ai_word_path] = wordPath
                st.session_state[K.ai_word_text] = wordText
                st.session_state[K.ai_word_chunks] = regFunc.split_text(wordText)
                st.session_state[K.ai_word_signature] = signature
            wordText = st.session_state[K.ai_word_text]
            chunks = st.session_state[K.ai_word_chunks]
            st.caption(f"提取正文 {len(wordText)} 字")
            st.caption(f"分为 {len(chunks)} 片处理")
    AIModelNamePack = [st.selectbox(
        "AI模型",
        ["DeepSeek", "通义千问", "Kimi"],
        key="ai_gener_model",
    )]
    quesTypePack = st.multiselect(
        "请选择要生成的题型",
        dynaQuesType,
        ["单选题", "多选题", "判断题"],
    )
    if refSource == "上传Word文档":
        quesCount = st.number_input("请输入要生成的题目数量", min_value=1, max_value=100, value=80, step=1, key="ai_ques_count_word")
    else:
        quesCount = st.number_input("请输入要生成的题目数量", min_value=1, max_value=20, value=10, step=1, key="ai_ques_count_text")
    if table is not None and chunks and AIModelNamePack != [] and quesTypePack != []:
        buttonGener = st.button("生成试题")
        if buttonGener:
            if chapter is None and textChapter != "":
                sql = f"SELECT ID from questionaff where chapterName = '{textChapter}' and StationCN = '{chosenStationCN}'"
                if not execute_sql(cur, sql):
                    sql = f"INSERT INTO questionaff(chapterName, StationCN, chapterRatio, examChapterRatio) VALUES ('{textChapter}', '{chosenStationCN}', 5, 5)"
                    execute_sql_and_commit(conn, cur, sql)
                    st.toast(f"新的章节: :red[{textChapter}]添加完毕")
                chapter = textChapter
            if chapter is not None and table == "站室题库" or table == "公共题库":
                if st.session_state[K.debug]:
                    os.system("cls")
                generQuesCount, displayQues, generQuesCountPack = 0, "", []
                infoArea = st.empty()
                for quesType in quesTypePack:
                    gqc = 0
                    for AIModelName in AIModelNamePack:
                        with infoArea.container(border=True):
                            st.info(f"正在使用 :red[{AIModelName}大模型] 进行:blue[{quesType}] 试题生成, 请稍等...")
                        raw_texts = []
                        requested = 0
                        chunk_base, chunk_remainder = divmod(quesCount, len(chunks))
                        for chunk_idx, chunk in enumerate(chunks):
                            if requested >= quesCount:
                                break
                            quota = chunk_base + (1 if chunk_idx < chunk_remainder else 0)
                            if quota <= 0:
                                continue
                            if refSource == "上传Word文档":
                                with infoArea.container(border=True):
                                    st.info(f"正在处理第 {chunk_idx + 1}/{len(chunks)} 片...")
                            remaining = quota
                            while remaining > 0 and requested < quesCount:
                                batch = min(8, remaining, quesCount - requested)
                                if AIModelName == "Kimi":
                                    raw = kimi_AI_GenerQues(chunk, quesType, batch)
                                elif AIModelName == "DeepSeek":
                                    raw = deepseek_AI_GenerQues(chunk, quesType, batch)
                                elif AIModelName == "通义千问":
                                    raw = tongyi_AI_GenerQues(chunk, quesType, batch)
                                else:
                                    raw = ""
                                if raw:
                                    raw_texts.append(raw)
                                requested += batch
                                remaining -= batch
                        ques = "\n".join(raw_texts)
                        quesPack = ques.split("题型")
                        for each in quesPack:
                            if each != "":
                                quesHeader, qOption, Option, qAnswer, qAnalysis, flagSuccess = "", "", [], "", "", True
                                temp = each[:10]
                                for dqt in dynaQuesType:
                                    if temp.find(dqt) != -1:
                                        quesType = dqt
                                        break
                                b1 = each.find("试题")
                                if b1 != -1:
                                    each = each[b1 + 3:]
                                    c1 = each.find("标准答案")
                                    c2 = each.find("试题解析")
                                    b2 = each.find("选项")
                                    if c1 != -1 and c2 != -1:
                                        if quesType == "填空题":
                                            quesHeader = each[:c1].replace("\n\n", "").replace("\n", "").replace("**", "").replace("无选项，填写空白处即可。", "").replace("无选项，本题为填空题", "").replace("选项：", "").strip()
                                        else:
                                            quesHeader = each[:b2].replace("\n\n", "").replace("\n", "").replace("**", "").strip()
                                        if quesHeader.startswith("*: "):
                                            quesHeader = quesHeader[3:]
                                        if quesType == "单选题" or quesType == "多选题":
                                            b3 = each.find("标准答案")
                                            if b3 != -1:
                                                Option = each[b2 + 3:b3].replace("\n\n", "").replace("正确的？ 选项：", "").replace("正确的？", "").strip().split("\n")
                                                displayOption = each[b2 + 3:b3].replace("**", "").replace("正确的？ 选项：", "").replace("正确的？", "").strip()
                                                displayOption = displayOption.replace("A. ", "\n\nA. ").replace("B. ", "\nB. ").replace("C. ", "\nC. ").replace("D. ", "\nD. ").replace("E. ", "\nE. ").replace("F. ", "\nF. ").replace("G. ", "\nG. ").replace("H. ", "\nH. ")
                                                for each2 in Option:
                                                    for each3 in chars:
                                                        each2 = each2.replace(f"{each3}.", "").strip()
                                                    qOption = qOption + each2 + ";"
                                                if AIModelName == "通义千问" and len(Option) == 1:
                                                    qOption = qOption[:-1]
                                                    qOption = qOption.replace("  ", ";")
                                                    revDisplayOption = str(displayOption)
                                                    revDisplayOption = revDisplayOption.replace("A. ", "\n\nA. ").replace("B. ", "\nB. ").replace("C. ", "\nC. ").replace("D. ", "\nD. ").replace("E. ", "\nE. ").replace("F. ", "\nF. ").replace("G. ", "\nG. ").replace("H. ", "\nH. ")
                                                    displayOption = revDisplayOption
                                                qOption = qOption.replace("；", ";")
                                                if qOption.endswith(";"):
                                                    qOption = qOption[:-1]
                                                if st.session_state[K.debug]:
                                                    print(f"Option:{Option} qOption:{qOption}")
                                                b4 = each.find("试题解析")
                                                if b4 != -1:
                                                    qAnswer = each[b3 + 5:b4].replace("\n", "").replace("*", "").strip()
                                                    displayAnswer = qAnswer
                                                    qAnalysis = each[b4 + 5:].replace("\n", "").replace("*", "").strip()
                                                    if quesType == "单选题":
                                                        m = re.search(r"[A-Ha-h]", qAnswer)
                                                        qAnswer = ord(m.group(0).upper()) - 65 if m else -1
                                                        displayAnswer = chr(65 + qAnswer) if 0 <= qAnswer <= 7 else "?"
                                                        if qAnswer < 0 or qAnswer > 7:
                                                            flagSuccess = False
                                                    elif quesType == "多选题":
                                                        letters = sorted(set(c.upper() for c in re.findall(r"[A-Ha-h]", qAnswer)))
                                                        if not letters:
                                                            flagSuccess = False
                                                        else:
                                                            qAnswer = ";".join(str(ord(c) - 65) for c in letters)
                                                            displayAnswer = "".join(letters)
                                        elif quesType == "判断题":
                                            if each[c1 + 5:c2].find("正确") != -1 or each[c1 + 5:c2].find("A") != -1:
                                                qAnswer = "1"
                                                displayAnswer = "正确"
                                            else:
                                                qAnswer = "0"
                                                displayAnswer = "错误"
                                            displayOption = "A. 正确\nB. 错误\n"
                                            qAnalysis = each[c2 + 5:].replace("\n", "").replace("*", "").strip()
                                        elif quesType == "填空题":
                                            displayOption = ""
                                            qAnswer = each[c1 + 5:c2].replace("\n", "").replace("*", "").replace("无选项", "").replace("；", ";").replace("，", ";").replace("。", "").replace("、", ";").strip()
                                            if qAnswer.startswith(":"):
                                                qAnswer = qAnswer[1:]
                                            displayAnswer = qAnswer
                                            qAnalysis = each[c2 + 5:].replace("\n", "").replace("*", "").strip()
                                            i = 12
                                            while i > 0:
                                                if quesHeader.find("_" * i) != -1:
                                                    quesHeader = quesHeader.replace("_" * i, "()")
                                                i -= 1
                                    if quesHeader.startswith(":"):
                                        quesHeader = quesHeader[1:].strip()
                                    if qAnalysis.startswith(":"):
                                        qAnalysis = qAnalysis[1:].strip()
                                    if qAnalysis.endswith("---"):
                                        qAnalysis = qAnalysis[:-3].strip()
                                    if quesType in ("单选题", "多选题"):
                                        option_count = len([x for x in qOption.split(";") if x.strip()])
                                        if option_count < 2:
                                            flagSuccess = False
                                        if quesType == "单选题":
                                            answers = [qAnswer] if isinstance(qAnswer, int) and qAnswer >= 0 else []
                                        else:
                                            answers = [int(x) for x in str(qAnswer).split(";") if x != ""]
                                        if not answers or any(a >= option_count for a in answers):
                                            flagSuccess = False
                                    if quesType == "填空题" and str(qAnswer).strip() == "":
                                        flagSuccess = False
                                    if st.session_state[K.debug]:
                                        print(f"debug: 题目:[{quesHeader}] 选项:[{qOption}], 标准答案:[{qAnswer}] 答题解析:[{qAnalysis}]")
                                    if quesType == "填空题":
                                        quesHeader = quesHeader.replace("选项未给出，需要学生在横线上填写正确答案。", "").replace("选项:", "")
                                if qAnswer != "" and quesHeader != "" and len(str(qAnswer)) < 200 and len(quesHeader) < 200 and flagSuccess:
                                    if table == "公共题库":
                                        sql = "SELECT ID from commquestions where Question = %s and qType = %s"
                                        if not execute_sql(cur, sql, (quesHeader, quesType)):
                                            sql = "INSERT INTO commquestions(Question, qOption, qAnswer, qType, qAnalysis, SourceType) VALUES(%s, %s, %s, %s, %s, %s)"
                                            params = (quesHeader, qOption, qAnswer, quesType, qAnalysis, f"AI-LLM-{AIModelName}")
                                            execute_sql_and_commit(conn, cur, sql, params)
                                            generQuesCount += 1
                                            gqc += 1
                                            displayQues = displayQues + f":blue[**第{generQuesCount}题:**]\n\n:red[题型: ]{quesType}\n\n:red[题目: ]{quesHeader}\n\n:red[选项: ]\n{displayOption}\n\n:red[答案: ]{displayAnswer}\n\n:red[解析: ]{qAnalysis}\n\n{'-' * 40}\n\n"
                                    elif table == "站室题库":
                                        sql = "SELECT ID from questions where Question = %s and qType = %s and StationCN = %s and chapterName = %s"
                                        if not execute_sql(cur, sql, (quesHeader, quesType, chosenStationCN, chapter)):
                                            sql = "INSERT INTO questions(Question, qOption, qAnswer, qType, qAnalysis, StationCN, chapterName, SourceType) VALUES(%s, %s, %s, %s, %s, %s, %s, %s)"
                                            params = (quesHeader, qOption, qAnswer, quesType, qAnalysis, chosenStationCN, chapter, f"AI-LLM-{AIModelName}")
                                            execute_sql_and_commit(conn, cur, sql, params)
                                            generQuesCount += 1
                                            gqc += 1
                                            displayQues = displayQues + f":blue[**第{generQuesCount}题:**]\n\n:red[题型: ]{quesType}\n\n:red[题目: ]{quesHeader}\n\n:red[选项: ]\n{displayOption}\n\n:red[答案: ]{displayAnswer}\n\n:red[解析: ]{qAnalysis}\n\n{'-' * 40}\n\n"
                    generQuesCountPack.append(gqc)
                infoArea.empty()
                if generQuesCount > 0:
                    tempInfo = f"试题生成完毕, 总计生成试题{generQuesCount}道, 其中"
                    for index, value in enumerate(quesTypePack):
                        tempInfo = tempInfo + f"{value}: {generQuesCountPack[index]}道, "
                    st.success(tempInfo[:-2])
                    st.subheader("具体如下:", divider="green")
                    st.markdown(displayQues)
                    if table == "公共题库":
                        updateKeyAction(f"A.I.生成试题{generQuesCount}道至{table}题库")
                    elif table == "站室题库":
                        updateKeyAction(f"A.I.生成试题{generQuesCount}道至{table}题库{chapter}章节")
                else:
                    st.info("A.I.未生成到任何试题, 请检查参考资料是否正确或是生成的试题已经在题库中")
            else:
                st.warning("站室题库请选择章节")
    else:
        st.info("请设置各选项和添加参考资料")


def ClearMP():
    buttonSubmit = st.button(f"清空 {st.session_state[K.userCName]} 错题集", type="primary")
    if buttonSubmit:
        bcArea = st.empty()
        with bcArea.container():
            st.button("确认清空", type="secondary", on_click=ClearMPAction, args=(bcArea,))


def ClearMPAction(bcArea):
    execute_sql_and_commit(conn, cur, sql=f"DELETE from morepractise where userName = {st.session_state[K.userName]}")
    bcArea.empty()
    st.success("当前用户错题集已重置")
    updateKeyAction("重置当前用户错题集")


def studyinfo():
    study = sac.segmented(
        items=[
            sac.SegmentedItem(label="学习进度", icon="grid-3x2-gap"),
            sac.SegmentedItem(label="错题集", icon="list-stars"),
            sac.SegmentedItem(label="章节时间线", icon="clock-history"),
            sac.SegmentedItem(label="登录热度图", icon="calendar3-week"),
            sac.SegmentedItem(label="学习记录重置", icon="bootstrap-reboot"),
            sac.SegmentedItem(label="错题集重置", icon="journal-x"),
        ], align="center", color="red"
    )
    if study == "学习进度":
        studyinfoDetail()
    elif study == "错题集":
        displayErrorQues()
    elif study == "章节时间线":
        generTimeline()
    elif study == "登录热度图":
        cal_heatmap()
    elif study == "学习记录重置":
        studyReset()
    elif study == "错题集重置":
        ClearMP()
    if study is not None:
        updateActionUser(st.session_state[K.userName], f"查看信息-{study}", st.session_state[K.loginTime])


def cal_heatmap():
    display_area = st.empty()
    currentYear = datetime.datetime.now().year
    query_date_start = f'{currentYear}-01-01'
    query_date_next = f'{currentYear + 1}-01-01'
    cal_data, raws_data = [], []
    if st.session_state[K.userType] == 'user':
        sql = ("SELECT DATE(login_date), count(*) from login_rec "
               "where userName = %s and login_date >= %s and login_date < %s "
               "group by DATE(login_date)")
        params = (st.session_state[K.userName], query_date_start, query_date_next)
    else:
        sql = ("SELECT DATE(login_date), count(*) from login_rec "
               "where login_date >= %s and login_date < %s "
               "group by DATE(login_date)")
        params = (query_date_start, query_date_next)
    rows = execute_sql(cur, sql, params)
    for row in rows:
        dayText = row[0].strftime("%Y-%m-%d") if hasattr(row[0], "strftime") else str(row[0])[:10]
        raws_data.append([row[0], int(row[1])])
        temp = {'value': int(row[1]), 'day': dayText}
        cal_data.append(temp)
    if raws_data:
        with display_area.container(border=True):
            df = pd.DataFrame(raws_data, columns=["日期", "登录次数"])
            calendar_chart = {
                "data": cal_data,
                "layout": {
                    "title": "登录热度图",
                    "type": "calendar",
                    "height": 500,
                    "from": query_date_start,
                    "to": f'{currentYear}-12-31',
                    "emptyColor": "#eeeeee",
                    "colors": ["#61cdbb", "#97e3d5", "#e8c1a0", "#f47560"],
                    "margin": {"top": 40, "right": 40, "bottom": 40, "left": 40},
                    "yearSpacing": 40,
                    "monthBorderColor": "#ffffff",
                    "dayBorderWidth": 2,
                    "dayBorderColor": "#ffffff",
                    "legends": [
                        {
                            "anchor": "bottom-right",
                            "direction": "row",
                            "translateY": 36,
                            "itemCount": 4,
                            "itemWidth": 42,
                            "itemHeight": 36,
                            "itemsSpacing": 14,
                            "itemDirection": "right-to-left",
                        }
                    ],
                },
            }
            nc.nivo_chart(data=calendar_chart["data"], layout=calendar_chart["layout"])
        sac.divider(color='blue')
        st.write(df)


def userRanking():
    study = sac.segmented(
        items=[
            sac.SegmentedItem(label="榜单", icon="bookmark-star"),
            sac.SegmentedItem(label="证书", icon="patch-check"),
            sac.SegmentedItem(label="荣誉榜", icon="mortarboard"),
        ], align="center", color="red"
    )
    if study == "榜单":
        displayUserRanking()
    elif study == "证书":
        displayCertificate()
    elif study == "荣誉榜":
        displayMedals()
    if study is not None:
        updateActionUser(st.session_state[K.userName], f"证书及榜单-{study}", st.session_state[K.loginTime])


def displayUserRanking():
    xData, yData, boardInfo = [], [], ""
    col1, col2, col3 = st.columns(3)
    boardType = col1.radio("榜单", options=["个人榜", "站室榜"], index=0, horizontal=True)
    heatmap = col2.radio("热力图", options=["Folium", "Pydeck"], index=0, horizontal=True)
    #maptype = col3.radio("地图", options=["OpenStreetMap", "高德"], index=0, horizontal=True)
    markertype = col3.radio("标记", options=["默认", "公司Logo"], index=1, horizontal=True)
    maptype = "高德"
    if boardType == "个人榜":
        sql = "SELECT userCName, StationCN, userRanking from users where userRanking > 0 order by userRanking DESC, ID limit 0, 10"
    elif boardType == "站室榜":
        # 为方便图表自动化处理, 所以添加了个无意义字段
        sql = "SELECT StationCN, StationCN, sum(userRanking) as Count from users GROUP BY StationCN having Count > 0 order by Count DESC"
    else:
        sql = ""
    rows = execute_sql(cur, sql)
    for index, row in enumerate(rows):
        xData.append(row[0])
        yData.append(row[2])
        if boardType == "个人榜":
            boardInfo = boardInfo + f"第 {index + 1} 名: {row[0]} 站室: {row[1]} 刷题数: {row[2]}\n\n"
        elif boardType == "站室榜":
            boardInfo = boardInfo + f"第 {index + 1} 名: {row[0]} 刷题数: {row[2]}\n\n"
        else:
            boardInfo = ""
    itemArea = st.empty()
    colors = ["lightslategray",] * len(rows)
    colors[0] = "crimson"
    fig = go.Figure(data=[go.Bar(x=xData, y=yData, marker_color=colors)])
    #fig.update_layout(font=dict(family="Courier New, monospace", size=18))
    fig.update_layout(title_text=f"{boardType[:-1]}刷题榜")
    with itemArea.container(border=True):
        st.plotly_chart(fig, theme="streamlit", alt=f"{boardType[:-1]}刷题榜柱状图")
        #st.bar_chart(data=pd.DataFrame({"用户": xData, "试题数": yData}), x="用户", y="试题数", color=(155, 17, 30))
    if boardType == "站室榜" and int(rows[0][2]) > 0:
        if heatmap == "Pydeck":
            data = []
            sql = """
                SELECT c.Latitude, c.Longitude
                FROM stations s
                JOIN hf_cn_city c ON s.location_id = c.Location_ID
                WHERE s.Station = %s
            """
            for row in rows:
                tmpTable = execute_sql(cur, sql, (row[0],))
                for i in range(int(row[2])):
                    data.append([tmpTable[0][0], tmpTable[0][1]])
            chart_data = pd.DataFrame(data, columns=["lat", "lng"],)
            st.pydeck_chart(
                pdk.Deck(
                    map_style="road",
                    initial_view_state=pdk.ViewState(
                        latitude=data[0][0],
                        longitude=data[0][1],
                        zoom=10,
                        pitch=50,
                    ),
                    layers=[
                        pdk.Layer(
                            "HexagonLayer",
                            data=chart_data,
                            get_position="[lng, lat]",
                            radius=200,
                            elevation_scale=4,
                            elevation_range=[0, 3000],
                            pickable=True,
                            extruded=True,
                            coverage=1,
                        ),
                        pdk.Layer(
                            "ScatterplotLayer",
                            data=chart_data,
                            get_position="[lng, lat]",
                            get_color="[37, 150, 209, 160]",
                            get_radius=200,
                            coverage=1,
                        ),
                    ],
                ),
                alt="站室刷题量热力地图",
            )
        elif heatmap == "Folium":
            heatData = []
            sql = "SELECT StationCN, sum(userRanking) as Ranking from users GROUP BY StationCN having Ranking > 0 order by Ranking DESC"
            rows = execute_sql(cur, sql)
            sql = """
                SELECT c.Latitude, c.Longitude
                FROM stations s
                JOIN hf_cn_city c ON s.location_id = c.Location_ID
                WHERE s.Station = %s
            """
            row = execute_sql(cur, sql, (rows[0][0],))[0]
            lat, lng = row[0], row[1]
            m = None
            if maptype == "OpenStreetMap":
                m = folium.Map(location=[lat, lng], zoom_start=11, TileLayer="OpenStreetMap", control_scale=True)
            elif maptype == "高德":
                m = folium.Map(
                    location=[lat, lng],
                    tiles="https://wprd01.is.autonavi.com/appmaptile?x={x}&y={y}&z={z}&lang=zh_cn&size=1&scl=1&style=7",
                    attr='高德-路网图',
                    zoom_start=11,
                    control_scale=True,
                    )
            for row in rows:
                row2 = execute_sql(cur, sql, (row[0],))[0]
                lat, lng = row2[0], row2[1]
                iframe = folium.IFrame(f"{row[0]} 刷题{row[1]}道")
                popup = folium.Popup(iframe, min_width=120, max_width=300)
                icon = folium.features.CustomIcon(
                    f"{IMAGES}/logos/cnaf-logo.png",
                    icon_size=(40, 40),
                    icon_anchor=(20, 40),
                    popup_anchor=(0, -40),
                )
                if markertype == "默认":
                    folium.Marker([lat, lng], popup=popup).add_to(m)
                elif markertype == "公司Logo":
                    folium.Marker([lat, lng], icon=icon, popup=popup).add_to(m)
                heatData.append([lat, lng, int(row[1])])
            HeatMap(heatData).add_to(m)
            minimap = MiniMap(
                toggle_display=True,
                width=120,
                height=120,
                minimized=True,
                )
            m.add_child(minimap)
            st_folium(m, use_container_width=True, height=430)
    st.subheader(boardInfo)


def generTimeline():
    timelineData, i = [], 1  # 初始化时间线数据和计数器
    # 构造SQL查询语句，获取指定站点和章节名的题目
    sql = f"SELECT chapterName from questionaff where StationCN = '{st.session_state[K.StationCN]}' and chapterName <> '错题集' order by ID"
    rows = execute_sql(cur, sql)  # 执行SQL查询，获取章节名列表
    for row in rows:
        # 判断章节名是否为"公共题库"，若不是则查询该章节的题目数量
        if row[0] != "公共题库":
            sql = f"SELECT Count(ID) from questions where chapterName = '{row[0]}'"
            quesCount = execute_sql(cur, sql)[0][0]
        else:
            # 若章节名为"公共题库"，则查询公共题库的题目数量
            sql = "SELECT Count(ID) from commquestions"
            quesCount = execute_sql(cur, sql)[0][0]
        # 构造SQL查询语句，获取指定用户名和章节名的学习时间信息
        sql = f"SELECT startTime from studyinfo where userName = '{st.session_state[K.userName]}' and chapterName = '{row[0]}' order by startTime"
        rows2 = execute_sql(cur, sql)  # 执行SQL查询，获取学习时间信息列表
        if rows2:
            # 格式化学习开始和结束时间
            trainingDate = time.strftime("%Y-%m-%d", time.localtime(rows2[0][0]))
            trainingDate2 = time.strftime("%Y-%m-%d", time.localtime(rows2[-1][0]))
            # 判断学习时间信息数量是否等于题目数量
            if len(rows2) == quesCount:
                temp = {"id": i, "content": row[0], "start": trainingDate, "end": trainingDate2}  # 记录完整学习时间范围
            else:
                temp = {"id": i, "content": row[0], "start": trainingDate, "type": "point"}  # 记录学习开始时间
            timelineData.append(temp)  # 将学习记录添加到时间线数据中
            i += 1  # 计数器自增
    #st.write(timelineData)
    if timelineData:
        timeline = st_timeline(timelineData, groups=[], options={}, height="300px")  # 构造时间线组件
        if timeline is not None:
            if "end" in timeline:
                st.write(f"章节: :green[{timeline['content']}] 练习开始时间: :blue[{timeline['start']}] 完成时间: :orange[{timeline['end']}]")  # 输出包含完成时间的章节学习记录
            else:
                st.write(f"章节: :green[{timeline['content']}] 练习开始时间: :blue[{timeline['start']}]")  # 输出仅包含开始时间的章节学习记录
    else:
        st.write(":red[暂无学习记录]")  # 输出无学习记录提示


def displayCertificate():
    flagGener, flagInfo = False, True

    # 查询考试名称
    sql = f"SELECT examName from examidd where StationCN = '{st.session_state[K.StationCN]}' and examName <> '练习题库' order by ID"
    rows = execute_sql(cur, sql)

    for row in rows:
        # 查询考试结果
        sql = f"SELECT userCName, examScore, examDate, CertificateNum, ID from examresult where userName = '{st.session_state[K.userName]}' and examName = '{row[0]}' and examPass = 1 order by examScore DESC limit 0, 1"
        rows2 = execute_sql(cur, sql)

        if rows2:
            flagGener = True

            # 显示打印证书提示
            if flagGener and flagInfo:
                st.write(":orange[如需打印, 请打开 :green[程序目录下Image/Certificate] 或者点击下载证书]")
                flagInfo = False

            examDetail = rows2[0]

            with st.expander(label=f"{row[0]}", expanded=False):
                # 格式化考试日期
                examDateDetail = time.strftime("%Y%m%d%H%M%S", time.localtime(examDetail[2]))

                # 获取最大证书编号
                if examDetail[3] == 0:
                    sql = "SELECT Max(CertificateNum) from examresult"
                    maxCertNum = execute_sql(cur, sql)[0][0] + 1
                else:
                    maxCertNum = examDetail[3]

                # 生成证书文件路径
                ensure_dir(CERT_IMAGES)
                certFile = f"{CERT_IMAGES}/Cert-Num.{str(maxCertNum).rjust(5, '0')}-{st.session_state[K.userName]}-{examDetail[0]}-{row[0]}_{examDateDetail}.png"

                # 如果证书文件不存在
                if not os.path.exists(certFile):
                    # 根据成绩选择奖牌
                    if examDetail[1] >= 100:
                        medal = f"{IMAGES}/gold-award.png"
                    elif examDetail[1] >= 90:
                        medal = f"{IMAGES}/silver-award.png"
                    else:
                        medal = f"{IMAGES}/bronze-award.png"

                    # 格式化考试日期
                    examDate = time.strftime("%Y-%m-%d", time.localtime(examDetail[2]))

                    # 生成证书
                    generCertificate(certFile, medal, st.session_state[K.userCName], row[0], examDate, maxCertNum)

                # 如果证书文件存在
                if os.path.exists(certFile):
                    # 更新考试结果中的证书编号
                    sql = f"UPDATE examresult set CertificateNum = {maxCertNum} where ID = {examDetail[4]}"
                    execute_sql_and_commit(conn, cur, sql)

                    # 显示证书图片
                    st.image(certFile, alt="考试成绩证书")

                    # 提供证书下载按钮
                    with open(certFile, "rb") as file:
                        st.download_button(
                            label="下载证书",
                            data=file,
                            file_name=certFile[certFile.rfind("/") + 1:].replace("Cert", "证书"),
                            mime="image/png",
                            icon=":material/download:"
                        )
                    file.close()

    # 如果没有通过任何考试
    if not flagGener:
        st.info("您没有通过任何考试, 无法生成证书")


def generCertificate(certFile, medal, userCName, examName, examDate, maxCertNum):
    # 姓名位置数组
    namePosX = [866, 821, 796, 760, 726, 696]

    # 如果用户中文名的长度为2，则在其间添加空格
    if len(userCName) == 2:
        userCName = userCName[0] + " " + userCName[-1]

    # 加载字体文件
    font = ImageFont.truetype(f"{FONTS}/msyhbd.ttf", 70)
    font2 = ImageFont.truetype(f"{FONTS}/msyhbd.ttf", 30)
    font3 = ImageFont.truetype(f"{FONTS}/msyhbd.ttf", 36)
    font4 = ImageFont.truetype(f"{FONTS}/renaissance.ttf", 46)

    # 加载背景图片
    backpng = f'{IMAGES}/Certificate-bg.png'
    im = Image.open(backpng)

    # 加载奖牌图片
    imMedal = Image.open(medal)
    # 将奖牌图片粘贴到背景图片的指定位置
    im.paste(imMedal, (784, 860), imMedal)
    imMedal.close()

    # 创建绘图对象
    dr = ImageDraw.Draw(im)

    # 在指定位置绘制证书编号
    dr.text((160, 132), f"No.{str(maxCertNum).rjust(5, '0')}", font=font4, fill='grey')

    # 根据用户中文名的长度确定姓名的绘制位置
    if 0 <= len(userCName.replace(" ", "")) - 1 <= 5:
        dr.text((namePosX[len(userCName.replace(" ", "")) - 1], 460), userCName, font=font, fill='grey')
    else:
        dr.text((460, 460), userCName, font=font, fill='grey')

    # 在指定位置绘制考试名称
    dr.text((900 - int(len(examName) * 15), 710), examName, font=font2, fill='grey')

    # 在指定位置绘制考试日期
    dr.text((410, 940), examDate, font=font3, fill='grey')

    # 保存生成的证书图片
    im.save(certFile)
    im.close()


def displayMedals():
    # 从数据库中查询考试名称，排除练习题库，按ID排序
    sql = "SELECT examName from examidd where examName <> '练习题库' order by ID"
    # 执行SQL查询并获取结果
    rows = execute_sql(cur, sql)
    for row in rows:
        # 使用st.expander创建可折叠区域，默认不展开
        with st.expander(label=f"{row[0]}", expanded=False):
            # 创建6个等宽的列
            mcol1, mcol2, mcol3, mcol4, mcol5, mcol6 = st.columns(6)
            # 构建SQL查询语句，获取考试成绩前三名的用户信息
            sql = f"SELECT userCName, examScore, examDate from examresult where examName = '{row[0]}' and examPass = 1 order by examScore DESC limit 0, 3"
            # 执行SQL查询并获取结果
            rows2 = execute_sql(cur, sql)
            if rows2:
                # 如果查询结果不为空
                if len(rows2) > 0:
                    # 格式化日期
                    examDate = time.strftime("%Y-%m-%d", time.localtime(rows2[0][2]))
                    # 在第一列显示金牌图片
                    mcol3.image(f"{IMAGES}/gold-medal.png")
                    # 在第二列显示第一名用户信息
                    mcol4.write(f"##### :red[{rows2[0][0]}]")
                    mcol4.write(f"成绩: {rows2[0][1]}分")
                    mcol4.write(f"{examDate}")
                if len(rows2) > 1:
                    # 格式化日期
                    examDate = time.strftime("%Y-%m-%d", time.localtime(rows2[1][2]))
                    # 在第三列显示银牌图片
                    mcol1.image(f"{IMAGES}/silver-medal.png")
                    # 在第四列显示第二名用户信息
                    mcol2.write(f"##### :grey[{rows2[1][0]}]")
                    mcol2.write(f"成绩: {rows2[1][1]}分")
                    mcol2.write(f"{examDate}")
                if len(rows2) > 2:
                    # 格式化日期
                    examDate = time.strftime("%Y-%m-%d", time.localtime(rows2[2][2]))
                    # 在第五列显示铜牌图片
                    mcol5.image(f"{IMAGES}/bronze-medal.png")
                    # 在第六列显示第三名用户信息
                    mcol6.write(f"##### :orange[{rows2[2][0]}]")
                    mcol6.write(f"成绩: {rows2[2][1]}分")
                    mcol6.write(f"{examDate}")


def displayErrorQues():
    sql = f"SELECT Question, qOption, qAnswer, qType, qAnalysis, userAnswer, ID, WrongTime from morepractise where userAnswer <> '' and qAnswer <> userAnswer and userName = {st.session_state[K.userName]} order by WrongTime DESC"
    rows = execute_sql(cur, sql)
    if rows:
        for row in rows:
            #st.subheader("", divider="red")
            with st.expander(label=f"题目: {row[0]} 次数: {row[7]}", expanded=False):
                if row[3] == "单选题":
                    st.write(":red[标准答案:]")
                    option, userAnswer = [], ["A", "B", "C", "D"]
                    tmp = row[1].replace("；", ";").split(";")
                    for index, each in enumerate(tmp):
                        each = each.replace("\n", "").replace("\t", "").strip()
                        option.append(f"{userAnswer[index]}. {each}")
                    st.radio(" ", option, key=f"compare_{row[6]}", index=int(row[2]), horizontal=True, label_visibility="collapsed", disabled=True)
                    st.write(f"你的答案: :red[{userAnswer[int(row[5])]}] 你的选择为: :blue[错误]")
                elif row[3] == "多选题":
                    userOption = ["A", "B", "C", "D", "E", "F", "G", "H"]
                    st.write(":red[标准答案:]")
                    option = row[1].replace("；", ";").split(";")
                    orgOption = row[2].replace("；", ";").split(";")
                    for index, value in enumerate(option):
                        value = value.replace("\n", "").replace("\t", "").strip()
                        if str(index) in orgOption:
                            st.checkbox(f"{userOption[index]}. {value}:", value=True, disabled=True)
                        else:
                            st.checkbox(f"{userOption[index]}. {value}:", value=False, disabled=True)
                    userAnswer = row[5].replace("；", ";").split(";")
                    tmp = ""
                    for each in userAnswer:
                        tmp = tmp + userOption[int(each)] + ", "
                    st.write(f"你的答案: :red[{tmp[:-2]}] 你的选择为: :blue[错误]")
                elif row[3] == "判断题":
                    st.write(":red[标准答案:]")
                    option = ["A. 正确", "B. 错误"]
                    tmp = int(row[2]) ^ 1
                    st.radio(" ", option, key=f"compare_{row[6]}", index=tmp, horizontal=True, label_visibility="collapsed", disabled=True)
                    tmp = int(row[5]) ^ 1
                    st.write(f"你的答案: :red[{option[tmp]}] 你的选择为: :blue[错误]")
                elif row[3] == "填空题":
                    option = row[2].replace("；", ";").split(";")
                    userAnswer = row[5].replace("；", ";").split(";")
                    st.write(":red[标准答案:]")
                    for index, value in enumerate(option):
                        st.write(f"第{index + 1}个填空: :green[{value}]")
                    st.write("你的答案:")
                    for index, value in enumerate(userAnswer):
                        st.write(f"第{index + 1}个填空: :red[{value}]")
                    st.write("你的填写为: :blue[错误]")
                if row[4] != "":
                    if row[4].endswith("]"):
                        #st.write(row[4])
                        st.markdown(f"答案解析: {row[4][:-1]}]")
                    else:
                        st.markdown(f"答案解析: :green[{row[4]}]")
    else:
        st.info("暂无数据")


def studyReset():
    buttonSubmit = st.button("重置学习记录", type="primary")
    if buttonSubmit:
        st.button("确认重置", type="secondary", on_click=studyResetAction)


def studyResetAction():
    sql = f"DELETE from studyinfo where userName = {st.session_state[K.userName]}"
    execute_sql_and_commit(conn, cur, sql)
    st.success("学习记录已重置")
    updateKeyAction("重置学习记录")


def studyinfoDetail():
    # 创建三列布局
    scol1, scol2, scol3 = st.columns(3)

    # 查询特定条件下的题目数量
    sql = f"SELECT Count(ID) from questionaff where StationCN = '{st.session_state[K.StationCN]}' and chapterName <> '错题集' and chapterName <> '关注题集'"
    rows = execute_sql(cur, sql)
    # 显示章节总计
    scol1.metric(label="章节总计", value=rows[0][0], help="包含公共题库, 不含错题集")

    # 查询特定条件下的题目数量
    sql = f"SELECT Count(ID) from questions where StationCN = '{st.session_state[K.StationCN]}'"
    ct1 = execute_sql(cur, sql)[0][0]
    # 查询公共题库中的题目数量
    sql = "SELECT Count(ID) from commquestions"
    ct2 = execute_sql(cur, sql)[0][0]
    # 计算总题目数量
    ct = ct1 + ct2
    # 显示试题总计
    scol2.metric(label="试题总计", value=ct, help="包含公共题库, 不含错题集")

    # 查询已学习的试题数量
    sql = f"SELECT Count(ID) from studyinfo where userName = {st.session_state[K.userName]}"
    rows = execute_sql(cur, sql)
    # 显示已学习试题和完成率
    scol3.metric(label="已学习试题", value=f"{rows[0][0]} - {int(rows[0][0] / ct * 100)}%", help=f"总完成率: {int(rows[0][0] / ct * 100)}%")

    # 设置度量卡片的样式
    style_metric_cards(border_left_color="#8581d9")

    # 显示帮助信息
    helpInfo = ["点击页面⤴️右上角红圈处图标, 并选择Settings", "点击Choose app theme, colors and fonts", "选择Light或是Custom Theme"]
    st.write("###### :violet[如果上面3个标签无显示内容, 请按照以下步骤改用浅色主题]")

    # 显示操作步骤
    step = sac.steps(
        items=[
            sac.StepsItem(title='页面设置'),
            sac.StepsItem(title='主题设置'),
            sac.StepsItem(title='选择主题'),
        ], index=None, return_index=True
    )
    if step is not None:
        st.image(f"{IMAGES}/help/themesetup{step}.png", caption=f"{helpInfo[step]}", alt=f"主题设置步骤{step + 1}示意图")

    # 显示各章节进度详情
    with st.expander("各章节进度详情", icon=":material/format_list_bulleted:", expanded=True):
        # 查询公共题库中的题目数量
        sql = "SELECT Count(ID) from commquestions"
        ct = execute_sql(cur, sql)[0][0]
        if ct > 0:
            # 查询特定章节的已学习题目数量
            sql = f"SELECT Count(ID) from studyinfo where userName = {st.session_state[K.userName]} and chapterName = '公共题库'"
            cs = execute_sql(cur, sql)[0][0]
            # 显示公共题库的完成进度
            st.progress(value=cs / ct, text=f":blue[公共题库] 已完成 :orange[{int((cs / ct) * 100)}%]")

        # 查询特定条件下的章节名称
        sql = f"SELECT chapterName from questionaff where StationCN = '{st.session_state[K.StationCN]}' and chapterName <> '公共题库' and chapterName <> '错题集' order by ID"
        rows = execute_sql(cur, sql)
        for row in rows:
            # 查询特定章节的题目数量
            sql = f"SELECT Count(ID) from questions where StationCN = '{st.session_state[K.StationCN]}' and chapterName = '{row[0]}'"
            ct = execute_sql(cur, sql)[0][0]
            if ct > 0:
                # 查询特定章节的已学习题目数量
                sql = f"SELECT Count(ID) from studyinfo where userName = {st.session_state[K.userName]} and chapterName = '{row[0]}'"
                cs = execute_sql(cur, sql)[0][0]
                # 显示各章节的完成进度
                st.progress(value=cs / ct, text=f":blue[{row[0]}] 已完成 :orange[{int((cs / ct) * 100)}%]")


def userStatus():
    # 设置子标题和分隔线颜色
    st.subheader(":violet[在线用户状态]", divider="green")

    # 判断是否需要重新检查用户密码
    if st.session_state[K.userPwRecheck]:
        # 创建分段选择组件
        bc = sac.segmented(
            items=[
                # 在线用户状态选项
                sac.SegmentedItem(label="在线用户状态", icon="people"),
                # 重置所有用户状态选项
                sac.SegmentedItem(label="重置所有用户状态", icon="person-slash"),
            ], align="start", color="red"
        )

        # 判断用户选择的是哪个选项
        if bc == "在线用户状态":
            actionUserStatus()
        elif bc == "重置所有用户状态":
            # 创建重置所有用户状态的按钮
            buttonReset = st.button("重置所有用户状态", type="primary")
            if buttonReset:
                # 确认重置按钮
                st.button("确认重置", type="secondary", on_click=resetActiveUser)

        # 如果用户选择了某个选项，则更新用户状态
        if bc is not None:
            updateActionUser(st.session_state[K.userName], bc, st.session_state[K.loginTime])
    else:
        # 如果需要重新检查密码，则显示密码输入框
        vUserPW = st.text_input("请输入密码", max_chars=8, placeholder="请输入管理员密码, 以验证身份", type="password", autocomplete="off")

        # 判断用户是否输入了密码
        if vUserPW:
            # 验证用户输入的密码是否正确
            if verifyUserPW(st.session_state[K.userName], vUserPW)[0]:
                # 如果密码正确，重新运行当前函数
                st.rerun()
            else:
                # 如果密码错误，显示错误信息
                st.error("密码错误, 请重新输入")


def actionUserStatus():
    # SQL查询语句，获取活跃用户的信息
    sql = "SELECT userCName, userType, StationCN, actionUser, loginTime, activeTime_session, activeTime from users where activeUser = 1 order by loginTime desc, activeTime_session desc, activeTime desc, ID"
    # 执行SQL查询
    rows = execute_sql(cur, sql)
    # 将查询结果转换为DataFrame
    df = pd.DataFrame(rows, dtype=str)
    # 设置DataFrame的列名
    df.columns = ["姓名", "类型", "站室", "用户操作", "登录时间", "活动时间", "累计活动时间"]

    # 遍历查询结果
    for index, value in enumerate(rows):
        # 将登录时间转换为可读格式
        df.loc[index, "登录时间"] = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(int(df["登录时间"][index])))

        # 获取活动时间并转换为小时、分钟、秒格式
        activeTime = int(df.loc[index, "活动时间"])
        hTime = int(activeTime / 3600)
        mTime = int((activeTime % 3600) / 60)
        if mTime < 10:
            mTime = "0" + str(mTime)
        sTime = int(activeTime % 60)
        if sTime < 10:
            sTime = "0" + str(sTime)
        df.loc[index, "活动时间"] = f"{hTime}小时{mTime}分{sTime}秒"

        # 获取累计活动时间并转换为小时、分钟、秒格式
        activeTime = int(df.loc[index, "累计活动时间"])
        hTime = int(activeTime / 3600)
        mTime = int((activeTime % 3600) / 60)
        if mTime < 10:
            mTime = "0" + str(mTime)
        sTime = int(activeTime % 60)
        if sTime < 10:
            sTime = "0" + str(sTime)
        df.loc[index, "累计活动时间"] = f"{hTime}小时{mTime}分{sTime}秒"

    # 使用Streamlit显示DataFrame
    st.dataframe(df, width="stretch")


def _ensure_question_audit_column(conn, cur):
    """题库表幂等升级：questions / commquestions 增加审核状态列。"""
    for table in ("questions", "commquestions"):
        row = execute_sql(cur,
            "SELECT COUNT(*) FROM information_schema.COLUMNS "
            "WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME=%s AND COLUMN_NAME='auditStatus'",
            (table,))
        if not row or not row[0][0]:
            execute_sql_and_commit(conn, cur,
                f"ALTER TABLE {table} ADD COLUMN auditStatus VARCHAR(10) NOT NULL "
                "DEFAULT '未审核' COMMENT '审核状态'")
        idx = execute_sql(cur,
            "SELECT COUNT(*) FROM information_schema.STATISTICS "
            "WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME=%s AND INDEX_NAME='idx_auditStatus'",
            (table,))
        if not idx or not idx[0][0]:
            execute_sql_and_commit(conn, cur,
                f"ALTER TABLE {table} ADD KEY idx_auditStatus (auditStatus)")


@st.fragment
def actionQuesModify(row):
    option = []
    if len(row) == 8:
        qQuestion, qOption, qAnswer, qType, qAnalysis, StationCN, chapterName, SourceType = row
    else:
        qQuestion, qOption, qAnswer, qType, qAnalysis, SourceType = row
    st.session_state[K.qModifyQues_qType] = qType
    st.write(f"**此题为{qType}**")
    st.text_area(":blue[**题目**]", value=qQuestion, key="qModifyQues_Question")
    if qType == "单选题":
        qOption2 = qOption.split(";")
        st.session_state[K.qModifyQues_optionCount] = len(qOption2)
        for index, value in enumerate(qOption2):
            st.text_input(f":orange[**选项{chr(65 + index)}**]", value=value, key=f"qModifyQues_{index}")
            option.append(chr(65 + index))
        st.radio(":red[**答案**]", options=option, index=int(qAnswer), key="qModifyQues_Answer", horizontal=True)
    elif qType == "多选题":
        qOption2 = qOption.split(";")
        qAnswer2 = qAnswer.split(";")
        st.session_state[K.qModifyQues_optionCount] = len(qOption2)
        for index, value in enumerate(qOption2):
            st.text_input(f":orange[**选项{chr(65 + index)}**]", value=value, key=f"qModifyQues_{index}")
            if str(index) in qAnswer2:
                st.checkbox(":blue[**选择**]", value=True, key=f"qModifyQues_Answer_{index}")
            else:
                st.checkbox(":blue[**选择**]", value=False, key=f"qModifyQues_Answer_{index}")
    elif qType == "判断题":
        st.radio(":red[**答案**]", ["A. 正确", "B. 错误"], key="qModifyQues_Answer", index=int(qAnswer) ^ 1, horizontal=True)
    elif qType == "填空题":
        qAnswer2 = qAnswer.split(";")
        st.session_state[K.qModifyQues_optionCount] = len(qAnswer2)
        for index, value in enumerate(qAnswer2):
            st.text_input(":orange[**答案**]", value=value, key=f"qModifyQues_Answer_{index}")
    st.text_area(":green[**答案解析**]", value=qAnalysis, key="qModifyQues_Answer_Analysis")


def _init_ques_review_state():
    key = "ques_review"
    if key not in st.session_state:
        st.session_state[key] = {"table": "questions", "station": "", "chapter": "", "index": 0}


def _advance_ques_review(remaining):
    state = st.session_state[K.ques_review]
    if state["index"] >= remaining:
        state["index"] = max(0, remaining - 1)


def quesModify():
    """站室/公共题库审核：只载入未审核题目，通过或修改后即变为已审核。"""
    st.subheader(":green[试题审核]", divider="blue")
    st.markdown(
        "<style>"
        "div[data-testid='stMarkdownContainer'] p,"
        "div[data-testid='stMarkdownContainer'] li,"
        "label, input, textarea, button{font-size:16px!important;line-height:1.6!important}"
        "</style>", unsafe_allow_html=True)
    _init_ques_review_state()
    state = st.session_state[K.ques_review]

    stat_rows = execute_sql(cur,
        "SELECT 'questions', COUNT(*) FROM questions WHERE auditStatus='未审核' "
        "UNION ALL SELECT 'commquestions', COUNT(*) FROM commquestions WHERE auditStatus='未审核'")
    stat = {r[0]: r[1] for r in stat_rows}
    st.caption(f"待审核：站室题库 {stat.get('questions', 0)} 道 / 公共题库 {stat.get('commquestions', 0)} 道")

    table_choice = st.selectbox("选择题库", ["站室题库", "公共题库"],
                                index=0 if state["table"] == "questions" else 1,
                                key="qrev_table")
    tablename = "questions" if table_choice == "站室题库" else "commquestions"
    if state["table"] != tablename:
        state["table"] = tablename
        state["station"] = ""
        state["chapter"] = ""
        state["index"] = 0
        for widget_key in ("qrev_station", "qrev_chapter"):
            if widget_key in st.session_state:
                del st.session_state[widget_key]

    station = ""
    chapter = ""
    if tablename == "questions":
        stations = [r[0] for r in execute_sql(cur,
            "SELECT DISTINCT StationCN FROM questions "
            "WHERE auditStatus='未审核' AND StationCN IS NOT NULL ORDER BY StationCN")]
        station = st.selectbox("站室", [""] + stations, key="qrev_station")
        if state["station"] != station:
            state["station"] = station
            state["chapter"] = ""
            state["index"] = 0
            if K.qrev_chapter in st.session_state:
                del st.session_state[K.qrev_chapter]
        chapter_sql = ("SELECT DISTINCT chapterName FROM questions "
                       "WHERE auditStatus='未审核' AND chapterName IS NOT NULL")
        chapter_params = []
        if station:
            chapter_sql += " AND StationCN=%s"
            chapter_params.append(station)
        chapter_sql += " ORDER BY chapterName"
        chapters = [r[0] for r in execute_sql(cur, chapter_sql, tuple(chapter_params))]
        chapter = st.selectbox("章节", [""] + chapters, key="qrev_chapter")
    if state["chapter"] != chapter:
        state["chapter"] = chapter
        state["index"] = 0

    list_params = []
    if tablename == "questions":
        sql = ("SELECT ID, Question, qOption, qAnswer, qType, qAnalysis, StationCN, chapterName, SourceType "
               "FROM questions WHERE auditStatus='未审核'")
        if station:
            sql += " AND StationCN=%s"
            list_params.append(station)
        if chapter:
            sql += " AND chapterName=%s"
            list_params.append(chapter)
    else:
        sql = ("SELECT ID, Question, qOption, qAnswer, qType, qAnalysis, SourceType "
               "FROM commquestions WHERE auditStatus='未审核'")
    sql += " ORDER BY ID"
    rows = execute_sql(cur, sql, tuple(list_params))
    if state["index"] >= len(rows):
        state["index"] = max(0, len(rows) - 1)
    if not rows:
        st.info("当前筛选下没有待审核题目")
        return

    idx = state["index"]
    row = rows[idx]
    qid = row[0]
    key = f"qrev_{tablename}_{qid}"
    st.caption(f"第 {idx + 1} / {len(rows)} 条　ID={qid}　状态=未审核")
    st.caption(f"站室: {row[6]}　章节: {row[7]}　来源: {row[8]}" if tablename == "questions"
               else f"公共题库　来源: {row[6]}")
    st.caption("通过：仅改审核状态；保存并审核：保存修改、清空解析并改为已审核")

    st.text_area("题目", value=row[1] or "", key=f"{key}_q")
    st.text_area("选项(分号分隔)", value=row[2] or "", height=100, key=f"{key}_o")
    st.text_input("答案(索引从0开始；单选填数字，0=A、1=B...；多选填0;1;2...；判断填0=错误、1=正确；填空用分号分隔)", value=str(row[3] or ""), key=f"{key}_a")
    st.text_input("题型", value=row[4] or "-", disabled=True, key=f"{key}_t")
    st.text_area("答案解析(修改后将被清空)", value=row[5] or "", disabled=True, key=f"{key}_an")

    c1, c2, c3, c4 = st.columns(4)
    if c1.button("通过", key=f"{key}_pass"):
        execute_sql_and_commit(conn, cur,
            f"UPDATE {tablename} SET auditStatus='已审核' WHERE ID=%s", (qid,))
        _advance_ques_review(len(rows) - 1)
        st.rerun()
    if c2.button("保存并审核", type="primary", key=f"{key}_save"):
        execute_sql_and_commit(conn, cur,
            f"UPDATE {tablename} SET Question=%s, qOption=%s, qAnswer=%s, qAnalysis='', auditStatus='已审核' WHERE ID=%s",
            (st.session_state[f"{key}_q"], st.session_state[f"{key}_o"],
             st.session_state[f"{key}_a"], qid))
        clearModifyQues(qid, tablename, row[1:5])
        _advance_ques_review(len(rows) - 1)
        st.rerun()
    if c3.button("删除试题", key=f"{key}_del"):
        execute_sql_and_commit(conn, cur, f"DELETE FROM {tablename} WHERE ID=%s", (qid,))
        clearModifyQues(qid, tablename, row[1:5])
        _advance_ques_review(len(rows) - 1)
        st.rerun()
    if tablename == "questions" and c4.button("移至公共题库", key=f"{key}_move"):
        execute_sql_and_commit(conn, cur, "DELETE FROM questions WHERE ID=%s", (qid,))
        execute_sql_and_commit(conn, cur,
            "INSERT INTO commquestions(Question, qOption, qAnswer, qType, qAnalysis, SourceType, auditStatus) "
            "VALUES(%s,%s,%s,%s,'',%s,'未审核')",
            (row[1], row[2], row[3], row[4], row[8]))
        clearModifyQues(qid, tablename, row[1:5])
        _advance_ques_review(len(rows) - 1)
        st.rerun()

    st.divider()
    prev_col, next_col = st.columns(2)
    if prev_col.button("上一题", disabled=idx <= 0, key="qrev_prev"):
        state["index"] -= 1
        st.rerun()
    if next_col.button("下一题", disabled=idx >= len(rows) - 1, key="qrev_next"):
        state["index"] += 1
        st.rerun()


def moveQM(quesID, tablename, mRow):
    sql = f"DELETE from {tablename} where ID = {quesID}"
    execute_sql_and_commit(conn, cur, sql)
    sql = f"INSERT INTO commquestions(Question, qOption, qAnswer, qType, qAnalysis, SourceType) VALUES('{mRow[0]}', '{mRow[1]}', '{mRow[2]}', '{mRow[3]}', '{mRow[4]}', '{mRow[7]}')"
    execute_sql_and_commit(conn, cur, sql)
    st.toast("试题移至公共题库成功")


def actionQM(quesID, tablename, mRow):
    mOption, mAnswer, Option = "", "", ["A", "B", "C", "D", "E", "F", "G", "H"]
    mQues = st.session_state[K.qModifyQues_Question]
    mAnalysis = st.session_state[K.qModifyQues_Answer_Analysis]
    if st.session_state[K.qModifyQues_qType] == "单选题" or st.session_state[K.qModifyQues_qType] == "多选题":
        for i in range(st.session_state[K.qModifyQues_optionCount]):
            mOption = mOption + st.session_state[f"qModifyQues_{i}"] + ";"
        if mOption.endswith(";"):
            mOption = mOption[:-1]
        if st.session_state[K.qModifyQues_qType] == "单选题":
            for index, value in enumerate(Option):
                if value == st.session_state[K.qModifyQues_Answer]:
                    mAnswer = index
                    break
        else:
            for i in range(st.session_state[K.qModifyQues_optionCount]):
                if st.session_state[f"qModifyQues_Answer_{i}"]:
                    mAnswer = mAnswer + str(i) + ";"
            if mAnswer.endswith(";"):
                mAnswer = mAnswer[:-1]
    elif st.session_state[K.qModifyQues_qType] == "判断题":
        if "正确" in st.session_state[K.qModifyQues_Answer]:
            mAnswer = 1
        else:
            mAnswer = 0
    elif st.session_state[K.qModifyQues_qType] == "填空题":
        for i in range(st.session_state[K.qModifyQues_optionCount]):
            mAnswer = mAnswer + st.session_state[f"qModifyQues_Answer_{i}"] + ";"
        if mAnswer.endswith(";"):
            mAnswer = mAnswer[:-1]
    sql = f"UPDATE {tablename} set Question = '{mQues}', qOption = '{mOption}', qAnswer = '{mAnswer}', qAnalysis = '{mAnalysis}' where ID = {quesID}"
    execute_sql_and_commit(conn, cur, sql)
    clearModifyQues(quesID, tablename, mRow)
    for key in st.session_state.keys():
        if key.startswith("qModifyQues_"):
            del st.session_state[key]
    st.toast("试题修改成功")


def actionDelQM(quesID, tablename, mRow):
    sql = f"DELETE from {tablename} where ID = {quesID}"
    execute_sql_and_commit(conn, cur, sql)
    clearModifyQues(quesID, tablename, mRow)
    for key in st.session_state.keys():
        if key.startswith("qModifyQues_"):
            del st.session_state[key]
    st.toast("试题删除成功")


def aboutReadme():
    new_content = ''
    package_pack = ['Streamlit', 'Pandas', 'Plotly', 'Openai', 'Moonshot', 'Folium', 'Python-docx', 'Openpyxl', 'XlsxWriter']
    with open(f'{README_FILE}', 'r', encoding='utf-8') as file:
        lines = file.readlines()

    verinfo, verLM, likeCM = getAppVerInfo()
    app_version = f'{APP_VERSION}.{verinfo}'
    app_lm = time.strftime('%Y-%m-%d %H:%M', time.localtime(verLM))
    for line in lines:
        if line.startswith("    ![E-Test ver]"):
            line = f"    ![E-Test ver](https://img.shields.io/badge/ver-{app_version}-blue.svg)"
        elif line.startswith("    ![E-Test updated]"):
            line = f"    ![E-Test updated](https://img.shields.io/badge/updated-{app_lm.replace('-', '/')[:10]}%20{app_lm[-5:]}-orange.svg)"
        elif line.startswith("      !["):
            for each in package_pack:
                if line.startswith(f"      ![{each}]"):
                    package_ver = importlib.metadata.version(each)
                    line = f"      ![{each}](https://img.shields.io/badge/{each.replace('-', '_')}-{package_ver}-blue.svg)"
                    break
        new_content = new_content + line + "\n"
    new_content = new_content.replace('\n\n', '\n')
    with open(f"{README_FILE}", "w", encoding='utf-8') as f:
        f.write(new_content)

    st.markdown(open(f"{README_FILE}", "r", encoding="utf-8").read(), unsafe_allow_html=True)


def training():
    flagProc, failInfo = True, ""
    if st.session_state[K.examType] == "exam":
        quesType = []
        sql = f"SELECT paramName from setup_{st.session_state[K.StationCN]} where paramType = 'questype' and param = 1 order by ID"
        rows = execute_sql(cur, sql)
        for row in rows:
            quesType.append([row[0], getParam(f"{row[0]}数量", st.session_state[K.StationCN])])
        for each in quesType:
            quesTypeCount = 0
            tmp = each[0].replace("数量", "")
            sql = f"SELECT count(ID) from questions where qType = '{tmp}' and StationCN = '{st.session_state[K.StationCN]}'"
            quesTypeCount += int(execute_sql(cur, sql)[0][0])
            sql = f"SELECT count(ID) from commquestions where qType = '{tmp}'"
            quesTypeCount += int(execute_sql(cur, sql)[0][0])
            if quesTypeCount < each[1]:
                flagProc = False
                failInfo = failInfo + f"{tmp}/"
    elif st.session_state[K.examType] == "training":
        quesType = [["单选题", 30], ["多选题", 10], ["判断题", 10], ["填空题", 0]]
        sql = f"SELECT mcq, mmcq, tfq, fibq from indivquescount where userName = {st.session_state[K.userName]}"
        rows = execute_sql(cur, sql)
        if rows:
            row = rows[0]
            for i in range(4):
                quesType[i][1] = row[i]
        else:
            sql = f"INSERT INTO indivquescount (userName, mcq, mmcq, tfq, fibq) VALUES({st.session_state[K.userName]}, {quesType[0][1]}, {quesType[1][1]}, {quesType[2][1]}, {quesType[3][1]})"
            execute_sql_and_commit(conn, cur, sql)
    if flagProc:
        generPack, examIDPack, chapterPack, genResult = [], [], [], []
        generQues = st.empty()
        with generQues.container():
            if st.session_state[K.examType] == "exam":
                date = int(time.time())
                sql = f"SELECT examName from examidd where StationCN = '{st.session_state[K.StationCN]}' and validDate >= {date} order by validDate"
                rows = execute_sql(cur, sql)
                for row in rows:
                    examIDPack.append(row[0])
                examName = st.selectbox("请选择考试场次", examIDPack, index=None)
                if examName:
                    generButtonQues = st.button("开始考试")
                    if generButtonQues:
                        st.session_state[K.examName] = examName
                        st.spinner("正在生成题库...")
                        reviseQues()
                        sql = "SELECT chapterName from questionaff where chapterName <> '错题集' and chapterName <> '关注题集' and StationCN = '" + st.session_state[K.StationCN] + "'"
                        rows = execute_sql(cur, sql)
                        for row in rows:
                            chapterPack.append(row[0])
                        genResult = GenerExam(chapterPack, st.session_state[K.StationCN], st.session_state[K.userName], st.session_state[K.examName], st.session_state[K.examType], quesType, st.session_state[K.examRandom], False)
            elif st.session_state[K.examType] == "training":
                tCol1, tCol2, tCol3 = st.columns(3)
                generButtonQues = tCol1.button("生成题库")
                sql = "SELECT pyLM from verinfo where pyFile = 'chapterChosenType'"
                chapterChosenType = execute_sql(cur, sql)[0][0]
                with tCol2:
                    uCCT = sac.segmented(
                        items=[
                            sac.SegmentedItem(label="默认"),
                            sac.SegmentedItem(label="全选"),
                            sac.SegmentedItem(label="全不选"),
                        ], index=chapterChosenType, align="start", color="orange", return_index=True, size="sm",
                    )
                if uCCT != 0:
                    sql = f"UPDATE verinfo set pyLM = {uCCT} where pyFile = 'chapterChosenType'"
                    execute_sql_and_commit(conn, cur, sql)
                tCol3.checkbox(":red[**仅未学习试题**]", value=False, key="GenerNewOnly", help="仅从未学习试题中生成")
                indivCols = st.columns(4)
                for i in range(4):
                    quesType[i][1] = indivCols[i].number_input(quesType[i][0], min_value=0, max_value=100, value=quesType[i][1], step=1)
                ddCol1, ddCol2 = st.columns(2)
                ddCol1.write("**章节**")
                ddCol2.write("**权重**")
                for each in ["公共题库", "错题集", "关注题集"]:
                    ddCol1, ddCol2 = st.columns(2)
                    sql = f"SELECT chapterName, chapterRatio, ID from questionaff where StationCN = '{st.session_state[K.StationCN]}' and chapterName = '{each}'"
                    row = execute_sql(cur, sql)[0]
                    if uCCT == 0:
                        if each == "公共题库":
                            generPack.append(ddCol1.checkbox(f"**:blue[{row[0]}]**", value=False))
                        else:
                            generPack.append(ddCol1.checkbox(f"**:blue[{row[0]}]**", value=False))
                    elif uCCT == 1:
                        generPack.append(ddCol1.checkbox(f"**:blue[{row[0]}]**", value=True))
                    elif uCCT == 2:
                        generPack.append(ddCol1.checkbox(f"**:blue[{row[0]}]**", value=False))
                    ddCol2.slider("章节权重", min_value=1, max_value=10, value=row[1], step=1, key=f"tempCR_{row[2]}", on_change=updateCRTraining, label_visibility="collapsed")
                sql = "SELECT chapterName, chapterRatio, ID from questionaff where StationCN = '" + st.session_state[K.StationCN] + "' and chapterName <> '公共题库' and chapterName <> '错题集' and chapterName <> '关注题集' order by chapterName"
                rows = execute_sql(cur, sql)
                for row in rows:
                    ddCol1, ddCol2 = st.columns(2)
                    if uCCT == 0 or uCCT == 1:
                        generPack.append(ddCol1.checkbox(f"**:blue[{row[0]}]**", value=True))
                    elif uCCT == 2:
                        generPack.append(ddCol1.checkbox(f"**:blue[{row[0]}]**", value=False))
                    ddCol2.slider("章节权重", min_value=1, max_value=10, value=row[1], step=1, key=f"tempCR_{row[2]}", on_change=updateCRTraining, label_visibility="collapsed")
                if generButtonQues:
                    st.session_state[K.examName] = "练习题库"
                    sql = f"UPDATE indivquescount set mcq = {quesType[0][1]}, mmcq = {quesType[1][1]}, tfq = {quesType[2][1]}, fibq = {quesType[3][1]} where userName = {st.session_state[K.userName]}"
                    execute_sql_and_commit(conn, cur, sql)
                    for index, value in enumerate(generPack):
                        if value:
                            if index == 0:
                                chapterPack.append("公共题库")
                            elif index == 1:
                                chapterPack.append("错题集")
                            elif index == 2:
                                chapterPack.append("关注题集")
                            else:
                                chapterPack.append(rows[index - 3][0])
                    if chapterPack:
                        st.spinner("正在生成题库...")
                        reviseQues()
                        genResult = GenerExam(chapterPack, st.session_state[K.StationCN], st.session_state[K.userName], st.session_state[K.examName], st.session_state[K.examType], quesType, st.session_state[K.examRandom], st.session_state[K.GenerNewOnly])
                    else:
                        st.warning("请至少选择一个章节")
        if genResult:
            if genResult[0]:
                generQues.empty()
                if st.session_state[K.examType] == "exam":
                    st.success(f"题库生成完毕, 总共生成{genResult[1]}道试题, 请在👈左侧边栏选择开始考试")
                else:
                    st.success(f"题库生成完毕, 总共生成{genResult[1]}道试题, 请在👈左侧边栏选择题库练习")
                st.session_state[K.examTable] = genResult[2]
                st.session_state[K.examFinalTable] = genResult[3]
                st.session_state[K.curQues] = 0
                st.session_state[K.examStartTime] = int(time.time())
                st.session_state[K.confirmSubmit] = False
                st.session_state[K.flagCompleted] = False
                clearAnswerWidgetState()
                st.session_state[K.goto] = False
                st.session_state[K.radioCompleted] = False
                st.session_state[K.calcScore] = False
                st.session_state[K.delExam] = False
                st.session_state[K.trainingID] = str(time.strftime('%Y%m%d%H%M%S', time.localtime(int(time.time()))))
                if st.session_state[K.examType] != "training":
                    st.session_state[K.examChosen] = True
                    updateActionUser(st.session_state[K.userName], "生成考试试题", st.session_state[K.loginTime])
                else:
                    st.session_state[K.examChosen] = False
                    updateActionUser(st.session_state[K.userName], "生成练习试题", st.session_state[K.loginTime])
            else:
                st.session_state[K.examChosen] = False
                st.error("题库生成试题不满足要求, 请检查考试参数设置, 或个别题型试题候选数量不够, 或请联系管理员")
    else:
        st.error(f":red[⚠️] **{st.session_state[K.StationCN]}试卷生成失败, :red[{failInfo[:-1]}] 试题数量不足, 请检查题库设置或增加以上题型候选试题**")


def distributeCounts(names, weights, total):
    # 按权重分配题量, names/weights 已按优先级排好序
    if not names or total <= 0:
        return []
    count = min(len(names), total)
    chosenNames = names[:count]
    chosenWeights = [max(1, int(weights[i])) for i in range(count)]
    result = [1] * count
    remain = total - count
    if remain <= 0:
        return result
    weightSum = sum(chosenWeights)
    raw = [remain * weight / weightSum for weight in chosenWeights]
    for index in range(count):
        result[index] += int(raw[index])
    left = remain - sum(int(value) for value in raw)
    order = sorted(range(count), key=lambda i: (-(raw[i] - int(raw[i])), -chosenWeights[i], i))
    for index in order[:left]:
        result[index] += 1
    return result


def buildProfileTrainingParams(profile, stationCN, userName):
    # 个人画像 → training组卷参数, 只读取画像, 不修改用户画像
    scope = profile.get("trainingScope") if isinstance(profile, dict) else {}
    if not isinstance(scope, dict):
        scope = {}
    sources = scope.get("sources") if isinstance(scope.get("sources"), dict) else {}

    sql = "SELECT chapterName from questionaff where StationCN = %s order by ID"
    rows = execute_sql(cur, sql, (stationCN,))
    validChapters = [str(row[0]).strip() for row in rows if row and str(row[0]).strip()]
    specialChapters = ["公共题库", "错题集", "关注题集"]
    validSet = set(validChapters)
    for chapter in specialChapters:
        if chapter not in validSet:
            validSet.add(chapter)

    chapterAlias = {
        "错题": "错题集",
        "错题本": "错题集",
        "关注": "关注题集",
        "收藏": "关注题集",
        "公共": "公共题库",
        "公共题": "公共题库",
    }
    chapterItems = []
    for item in scope.get("chapters", []) if isinstance(scope.get("chapters"), list) else []:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip()
        name = chapterAlias.get(name, name)
        if name not in validSet:
            continue
        chapterItems.append({
            "name": name,
            "weight": int(max(1, min(10, int(float(item.get("weight") or 5))))),
            "priority": int(max(1, min(10, int(float(item.get("priority") or 5))))),
        })
    chapterItems.sort(key=lambda item: (item["priority"], -item["weight"], item["name"]))

    chapterPack, ratioPack = [], {}
    for item in chapterItems:
        if item["name"] not in chapterPack:
            chapterPack.append(item["name"])
            ratioPack[item["name"]] = item["weight"]

    wrongRatio = max(0.0, min(1.0, float(sources.get("wrong") or 0)))
    unlearnedRatio = max(0.0, min(1.0, float(sources.get("unlearned") or 0)))
    if wrongRatio > 0 and "错题集" in validSet and "错题集" not in chapterPack:
        chapterPack.append("错题集")
        ratioPack["错题集"] = max(2, int(round(wrongRatio * 10)))

    if not chapterPack:
        chapterPack = [chapter for chapter in validChapters if chapter not in specialChapters]
        if not chapterPack:
            chapterPack = [chapter for chapter in validChapters if chapter in specialChapters]

    quotedSetup = quote_identifier(f"setup_{stationCN}")
    sql = f"SELECT paramName from {quotedSetup} where paramType = 'questype' and param = 1 order by ID"
    allowedRows = execute_sql(cur, sql)
    allowedTypes = [str(row[0]).strip() for row in allowedRows if row and str(row[0]).strip()]
    if not allowedTypes:
        allowedTypes = ["单选题", "多选题", "判断题", "填空题"]

    typeAlias = {
        "单选": "单选题",
        "多选题": "多选题",
        "多选": "多选题",
        "判断": "判断题",
        "填空": "填空题",
        "选择题": "单选题",
    }
    qTypeItems = []
    seenTypes = set()
    for item in scope.get("questionTypes", []) if isinstance(scope.get("questionTypes"), list) else []:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip()
        name = typeAlias.get(name, name)
        if name not in allowedTypes or name in seenTypes:
            continue
        seenTypes.add(name)
        qTypeItems.append({
            "name": name,
            "weight": int(max(1, min(10, int(float(item.get("weight") or 5))))),
            "priority": int(max(1, min(10, int(float(item.get("priority") or 5))))),
        })
    qTypeItems.sort(key=lambda item: (item["priority"], -item["weight"], item["name"]))

    suggestedCount = int(max(1, min(100, int(float(scope.get("suggestedCount") or 20)))))
    if qTypeItems:
        counts = distributeCounts(
            [item["name"] for item in qTypeItems],
            [item["weight"] for item in qTypeItems],
            suggestedCount,
        )
        quesType = [[item["name"], count] for item, count in zip(qTypeItems, counts)]
    else:
        sql = "SELECT mcq, mmcq, tfq, fibq from indivquescount where userName = %s"
        rows = execute_sql(cur, sql, (userName,))
        if rows:
            fallbackNames = ["单选题", "多选题", "判断题", "填空题"]
            fallbackWeights = [max(0, int(row or 0)) for row in rows[0]]
            usable = [(name, weight) for name, weight in zip(fallbackNames, fallbackWeights) if weight > 0 and name in allowedTypes]
            if usable:
                usable.sort(key=lambda item: -item[1])
                counts = distributeCounts([name for name, _ in usable], [weight for _, weight in usable], suggestedCount)
                quesType = [[name, count] for (name, _), count in zip(usable, counts)]
            else:
                quesType = [["单选题", suggestedCount]]
        else:
            quesType = [["单选题", suggestedCount]]

    quesType = [[name, int(count)] for name, count in quesType if int(count) > 0]
    flagNewOnly = unlearnedRatio >= 0.4 and unlearnedRatio >= wrongRatio
    return chapterPack, quesType, ratioPack, flagNewOnly, normalizeSourceRatios(sources)


def applyGeneratedExamSession(genResult, actionName):
    st.session_state[K.examTable] = genResult[2]
    st.session_state[K.examFinalTable] = genResult[3]
    st.session_state[K.curQues] = 0
    st.session_state[K.examStartTime] = int(time.time())
    st.session_state[K.confirmSubmit] = False
    st.session_state[K.flagCompleted] = False
    clearAnswerWidgetState()
    st.session_state[K.goto] = False
    st.session_state[K.radioCompleted] = False
    st.session_state[K.calcScore] = False
    st.session_state[K.delExam] = False
    st.session_state[K.trainingID] = str(time.strftime('%Y%m%d%H%M%S', time.localtime(int(time.time()))))
    st.session_state[K.examChosen] = False
    updateActionUser(st.session_state[K.userName], actionName, st.session_state[K.loginTime])


def smartTraining():
    st.subheader(":violet[一键练习]", divider="rainbow")
    st.caption("根据个人能力画像设置练习范围、题型和题源比例；没有画像时使用普通练习题库生成方式。")

    if st.session_state[K.examType] != "training":
        st.warning("智能练习只在练习模式可用, 请先切换到练习模式")
        return

    profile = getUserAbilityProfile(st.session_state[K.userName])
    if not profile:
        st.info("当前用户暂无个人画像, 已切换到普通练习题库生成方式")
        st.caption("完成几次普通练习并积累错题后, 可到“个人画像”生成画像, 再使用一键练习。")
        training()
        return

    st.markdown(profile.get("reportMarkdown", ""))

    if not st.button("按画像生成练习", type="primary", key="smart_training_generate"):
        return

    chapterPack, quesType, ratioPack, flagNewOnly, sources = buildProfileTrainingParams(
        profile,
        st.session_state[K.StationCN],
        st.session_state[K.userName],
    )
    totalCount = sum(int(item[1]) for item in quesType)
    if not chapterPack or totalCount <= 0:
        st.error("画像中的练习范围无法转换为有效题库, 请重新生成个人画像")
        return

    st.session_state[K.examName] = "练习题库"
    reviseQues()
    genResult = GenerAdaptiveExam(
        chapterPack,
        st.session_state[K.StationCN],
        st.session_state[K.userName],
        st.session_state[K.examName],
        quesType,
        sources,
        ratioPack,
    )
    if not genResult or not genResult[0]:
        st.error("智能练习题库生成失败, 请检查题库候选题数量或重新生成个人画像")
        return

    applyGeneratedExamSession(genResult, "生成画像练习试题")
    st.success(f"智能练习题库生成完毕, 共 {genResult[1]} 道题, 请到左侧“题库练习”开始答题")
    st.markdown(
        "本次范围由画像自动设置："
        + "、".join(chapterPack)
        + f"；题型题量："
        + "、".join(f"{name} {count}题" for name, count in quesType)
        + f"；题源比例：错题{sources['wrong']:.0%} / 未学习{sources['unlearned']:.0%} / 普通题库{sources['normal']:.0%}"
    )


def getRecommendedQuestionRows(profile, stationCN, userName, limit=50):
    chapterPack, quesType, ratioPack, flagNewOnly, sources = buildProfileTrainingParams(
        profile, stationCN, userName
    )
    normalChapters = [each for each in chapterPack if each not in ("错题集", "公共题库", "关注题集")]
    includePublic = "公共题库" in chapterPack
    includeWrong = "错题集" in chapterPack
    seen = set()
    result = []

    def addRows(rows, sourceName, quota, reasonBuilder):
        ranked = sorted(rows, key=lambda row: (-float(ratioPack.get(row[5], 5)), str(row[0])))
        for row in ranked[:quota]:
            key = (str(row[0]), str(row[3]))
            if key in seen:
                continue
            seen.add(key)
            result.append({
                "来源": sourceName,
                "章节": str(row[5] or "未分类"),
                "题型": str(row[3] or "未分类"),
                "题干": str(row[0] or "")[:120],
                "推荐理由": reasonBuilder(row),
            })

    for qType, count in quesType:
        quotaPack = distributeSourceCounts(min(int(count), limit), sources)
        if includeWrong:
            sql = ("SELECT Question, qOption, qAnswer, qType, qAnalysis, %s, SourceType, WrongTime "
                   "from morepractise where qType = %s and userName = %s order by WrongTime DESC")
            rows = execute_sql(cur, sql, ("错题集", qType, userName))
            addRows(rows, "错题巩固", quotaPack["wrong"], lambda row: f"错题，错误频次 {int(row[7] or 0)}")

        if normalChapters:
            sql = ("SELECT Question, qOption, qAnswer, qType, qAnalysis, chapterName, SourceType from questions "
                   "where ID not in (SELECT cid from studyinfo where questable = 'questions' and userName = %s) "
                   "and StationCN = %s and qType = %s and ("
                   + " or ".join(["chapterName = %s"] * len(normalChapters)) + ")")
            params = [userName, stationCN, qType] + normalChapters
            rows = execute_sql(cur, sql, tuple(params))
            addRows(rows, "未学习题", quotaPack["unlearned"], lambda row: "画像范围内未学习题，优先覆盖")

            sql = ("SELECT Question, qOption, qAnswer, qType, qAnalysis, chapterName, SourceType from questions "
                   "where StationCN = %s and qType = %s and ("
                   + " or ".join(["chapterName = %s"] * len(normalChapters)) + ")")
            params = [stationCN, qType] + normalChapters
            rows = execute_sql(cur, sql, tuple(params))
            addRows(rows, "普通题库", quotaPack["normal"], lambda row: "画像范围内普通题，保持基础覆盖")

        if includePublic:
            sql = ("SELECT Question, qOption, qAnswer, qType, qAnalysis, %s, SourceType from commquestions "
                   "where ID not in (SELECT cid from studyinfo where questable = 'commquestions' and userName = %s) "
                   "and qType = %s")
            rows = execute_sql(cur, sql, ("公共题库", userName, qType))
            addRows(rows, "未学习题", quotaPack["unlearned"], lambda row: "公共题库未学习题，优先覆盖")

    return result[:limit], chapterPack, quesType, sources


def recommendedQuestions():
    st.subheader(":violet[推荐题单]", divider="rainbow")
    st.caption("根据个人画像生成推荐题目列表, 用于查看练什么和为什么练, 不会自动进入答题环节。")

    if st.session_state[K.examType] != "training":
        st.warning("推荐题单只在练习模式可用, 请先切换到练习模式")
        return

    profile = getUserAbilityProfile(st.session_state[K.userName])
    if not profile:
        st.info("当前用户暂无个人画像, 请先到“个人画像”生成画像")
        return

    rows, chapterPack, quesType, sources = getRecommendedQuestionRows(
        profile,
        st.session_state[K.StationCN],
        st.session_state[K.userName],
        limit=40,
    )
    if not rows:
        st.warning("暂未生成推荐题单, 请检查画像范围或题库候选题数量")
        return

    st.caption(
        "画像范围: " + "、".join(chapterPack)
        + f"；题源比例: 错题{sources['wrong']:.0%} / 未学习{sources['unlearned']:.0%} / 普通题库{sources['normal']:.0%}"
    )
    st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")
    st.caption("推荐题单仅作查看和训练建议, 不会改变当前答题流程。")


def specialPractice():
    st.subheader(":violet[专项练习卷]", divider="rainbow")
    st.caption("从个人画像的薄弱章节和题型中选择一个方向, 生成练习卷；仅用于 training 模式。")

    if st.session_state[K.examType] != "training":
        st.warning("专项练习卷只在练习模式可用, 请先切换到练习模式")
        return

    profile = getUserAbilityProfile(st.session_state[K.userName])
    if not profile:
        st.info("当前用户暂无个人画像, 请先到“个人画像”生成画像")
        return

    chapterPack, quesType, ratioPack, flagNewOnly, sources = buildProfileTrainingParams(
        profile,
        st.session_state[K.StationCN],
        st.session_state[K.userName],
    )
    if not chapterPack or not quesType:
        st.warning("画像中没有可用的专项范围, 请重新生成个人画像")
        return

    col1, col2 = st.columns(2)
    focusChapter = col1.selectbox("专项章节", chapterPack, index=0, key="special_practice_chapter")
    typeNames = [item[0] for item in quesType]
    focusType = col2.selectbox("专项题型", typeNames, index=0, key="special_practice_type")
    defaultCount = min(10, sum(int(item[1]) for item in quesType))
    questionCount = st.number_input("练习卷题量", min_value=5, max_value=50, value=max(5, defaultCount), step=5)

    if not st.button("生成专项练习卷", type="primary", key="special_practice_generate"):
        return

    focusRatio = {focusChapter: 10}
    if focusChapter == "错题集":
        focusRatio["错题集"] = 10
    focusSources = sources
    if focusChapter == "错题集":
        focusSources = {"wrong": 1.0, "unlearned": 0.0, "normal": 0.0}
    elif focusChapter == "公共题库":
        focusSources = {"wrong": 0.0, "unlearned": 0.3, "normal": 0.7}

    st.session_state[K.examName] = "练习题库"
    reviseQues()
    genResult = GenerAdaptiveExam(
        [focusChapter],
        st.session_state[K.StationCN],
        st.session_state[K.userName],
        st.session_state[K.examName],
        [[focusType, int(questionCount)]],
        focusSources,
        focusRatio,
    )
    if not genResult or not genResult[0]:
        st.error("专项练习卷生成失败, 请检查该章节/题型的候选题数量")
        return

    applyGeneratedExamSession(genResult, "生成专项练习试题")
    st.success(f"专项练习卷生成完毕, 共 {genResult[1]} 道题, 请到左侧“题库练习”开始答题")
    st.markdown(f"专项范围: {focusChapter} / {focusType}；题量: {questionCount}题")


def buildProfileDataSourceText(userName):
    lines = []
    hasData = False

    rows = execute_sql(cur, "SELECT COUNT(*), COUNT(DISTINCT chapterName), MAX(startTime) FROM studyinfo WHERE userName = %s", (userName,))
    if rows:
        learnCount = int(rows[0][0] or 0)
        chapterCount = int(rows[0][1] or 0)
        lastTime = rows[0][2]
        if learnCount:
            hasData = True
            lastText = datetime.datetime.fromtimestamp(int(lastTime)).strftime("%Y-%m-%d %H:%M:%S") if lastTime else "未知"
            lines.append(f"学习记录: 学习记录数 {learnCount} | 覆盖章节 {chapterCount} | 最近学习时间 {lastText}")

    rows = execute_sql(cur, "SELECT chapterName, COUNT(*) FROM studyinfo WHERE userName = %s GROUP BY chapterName ORDER BY COUNT(*) DESC LIMIT 8", (userName,))
    if rows:
        lines.append("学习章节分布: " + "、".join(f"{row[0]} {int(row[1] or 0)}次" for row in rows))

    rows = execute_sql(cur, "SELECT mcq, mmcq, tfq, fibq FROM indivquescount WHERE userName = %s", (userName,))
    if rows:
        lines.append("个人题型设置: 单选题 {0} / 多选题 {1} / 判断题 {2} / 填空题 {3}".format(*[int(value or 0) for value in rows[0]]))

    rows = execute_sql(cur, "SELECT userRanking FROM users WHERE userName = %s", (userName,))
    if rows:
        lines.append(f"学习积分(userRanking): {int(rows[0][0] or 0)}")

    rows = execute_sql(cur, "SELECT COUNT(*), AVG(examScore), MAX(examScore), SUM(CASE WHEN examPass = 1 THEN 1 ELSE 0 END) FROM examresult WHERE userName = %s", (userName,))
    if rows and int(rows[0][0] or 0) > 0:
        hasData = True
        examCount = int(rows[0][0] or 0)
        avgScore = float(rows[0][1] or 0)
        maxScore = int(rows[0][2] or 0)
        passCount = int(rows[0][3] or 0)
        lines.append(
            f"历史考试辅助数据(仅作参考): 考试次数 {examCount} | 平均分 {avgScore:.1f} | 最高分 {maxScore} | 合格次数 {passCount}"
        )

    return "\n\n".join(lines), hasData


def trainingDashboard():
    st.subheader(":violet[培训效果看板]", divider="rainbow")
    st.caption("以个人练习、错题收敛和学习覆盖为主, 不考试化统计；可按站室和时间范围查看培训重点。")

    ensureUserAbilityProfileTable()
    stationOptions = getStationCNALL(flagALL=True)
    if st.session_state[K.userType] == "supervisor":
        selectedStation = st.session_state[K.StationCN]
        st.caption(f"当前站室: {selectedStation}")
    else:
        defaultValue = st.session_state[K.StationCN] if st.session_state[K.StationCN] in stationOptions else stationOptions[0]
        selectedStation = st.selectbox("站室", stationOptions, index=stationOptions.index(defaultValue))

    rangeText = st.selectbox("时间范围", ("近7天", "近30天", "近90天", "全部"), index=1)
    daysMap = {"近7天": 7, "近30天": 30, "近90天": 90}
    stationWhere = "" if selectedStation == "全站" else " and u.StationCN = %s"
    stationParams = [] if selectedStation == "全站" else [selectedStation]

    if rangeText in daysMap:
        cutoff = int(time.time()) - daysMap[rangeText] * 86400
        studyWhere = " and si.startTime >= %s" + stationWhere
        studyParams = [cutoff] + stationParams
    else:
        studyWhere = stationWhere
        studyParams = list(stationParams)

    sql = ("SELECT COUNT(*), COUNT(DISTINCT si.userName), COUNT(DISTINCT si.chapterName) "
           "from studyinfo si JOIN users u on si.userName = u.userName where 1 = 1" + studyWhere)
    rows = execute_sql(cur, sql, tuple(studyParams))
    learnCount, activeUsers, coveredChapters = (0, 0, 0)
    if rows:
        learnCount, activeUsers, coveredChapters = int(rows[0][0] or 0), int(rows[0][1] or 0), int(rows[0][2] or 0)

    wrongWhere = "" if selectedStation == "全站" else " and u.StationCN = %s"
    wrongParams = [] if selectedStation == "全站" else [selectedStation]
    sql = ("SELECT COUNT(*), SUM(CASE WHEN m.WrongTime >= 3 THEN 1 ELSE 0 END), COUNT(DISTINCT m.userName) "
           "from morepractise m JOIN users u on m.userName = u.userName where m.WrongTime >= 1" + wrongWhere)
    rows = execute_sql(cur, sql, tuple(wrongParams))
    wrongCount, stubbornCount, wrongUsers = (0, 0, 0)
    if rows:
        wrongCount = int(rows[0][0] or 0)
        stubbornCount = int(rows[0][1] or 0)
        wrongUsers = int(rows[0][2] or 0)

    sql = ("SELECT COUNT(*), AVG(p.overallScore) from user_ability_profile p JOIN users u on p.userName = u.userName "
           "where 1 = 1" + wrongWhere)
    rows = execute_sql(cur, sql, tuple(wrongParams))
    profileCount, avgScore = (0, 0.0)
    if rows:
        profileCount = int(rows[0][0] or 0)
        avgScore = float(rows[0][1] or 0)

    mcol1, mcol2, mcol3, mcol4, mcol5 = st.columns(5)
    mcol1.metric("学习记录", learnCount)
    mcol2.metric("活跃员工", activeUsers)
    mcol3.metric("覆盖章节", coveredChapters)
    mcol4.metric("错题数", wrongCount)
    mcol5.metric("高频错题", stubbornCount)

    sql = ("SELECT si.chapterName, COUNT(*) as learn_count, COUNT(DISTINCT si.userName) as user_count "
           "from studyinfo si JOIN users u on si.userName = u.userName where 1 = 1" + studyWhere +
           " GROUP BY si.chapterName ORDER BY learn_count DESC LIMIT 12")
    rows = execute_sql(cur, sql, tuple(studyParams))
    if rows:
        chapterDf = pd.DataFrame(rows, columns=["章节", "学习次数", "学习人数"])
        st.markdown("### 章节练习分布")
        st.bar_chart(chapterDf.set_index("章节")["学习次数"])

    sql = ("SELECT COALESCE((SELECT q.chapterName from questions q where q.Question = m.Question "
           "and q.qType = m.qType and q.qAnswer = m.qAnswer and q.StationCN = m.StationCN ORDER BY q.ID LIMIT 1), '未分类') as chapterName, "
           "COUNT(*) as wrong_count, SUM(m.WrongTime) as wrong_times "
           "from morepractise m JOIN users u on m.userName = u.userName where m.WrongTime >= 1" + wrongWhere +
           " GROUP BY chapterName ORDER BY wrong_times DESC LIMIT 12")
    rows = execute_sql(cur, sql, tuple(wrongParams))
    if rows:
        st.markdown("### 高频薄弱章节")
        st.dataframe(pd.DataFrame(rows, columns=["章节", "错题数", "错误频次合计"]), hide_index=True, width="stretch")

    sql = ("SELECT u.userName, u.userCName, u.StationCN, "
           "COALESCE(s.learn_count, 0), COALESCE(w.wrong_count, 0), COALESCE(w.stubborn_count, 0), "
           "p.overallLevel, p.overallScore, s.last_time "
           "from users u "
           "LEFT JOIN (SELECT userName, COUNT(*) learn_count, MAX(startTime) last_time FROM studyinfo GROUP BY userName) s on u.userName = s.userName "
           "LEFT JOIN (SELECT userName, COUNT(*) wrong_count, SUM(CASE WHEN WrongTime >= 3 THEN 1 ELSE 0 END) stubborn_count FROM morepractise WHERE WrongTime >= 1 GROUP BY userName) w on u.userName = w.userName "
           "LEFT JOIN user_ability_profile p on u.userName = p.userName "
           "where 1 = 1" + wrongWhere +
           " ORDER BY stubborn_count DESC, wrong_count DESC, learn_count DESC, u.userName")
    rows = execute_sql(cur, sql, tuple(wrongParams))
    if rows:
        st.markdown("### 员工培训概览")
        table = []
        for row in rows:
            lastTime = row[8]
            lastText = datetime.datetime.fromtimestamp(int(lastTime)).strftime("%Y-%m-%d") if lastTime else ""
            table.append({
                "用户编码": row[0],
                "姓名": row[1],
                "站室": row[2],
                "学习记录": int(row[3] or 0),
                "错题数": int(row[4] or 0),
                "高频错题": int(row[5] or 0),
                "画像等级": row[6] or "",
                "画像分": row[7] if row[7] is not None else 0,
                "最近学习": lastText,
            })
        st.dataframe(pd.DataFrame(table), hide_index=True, width="stretch")


@st.fragment
def updateCRTraining():
    for key in st.session_state.keys():
        if key.startswith("tempCR_"):
            upID = key[key.find("_") + 1:]
            sql = f"UPDATE questionaff SET chapterRatio = {st.session_state[key]} WHERE ID = {upID}"
            execute_sql_and_commit(conn, cur, sql)


def updateCRExam():
    for key in st.session_state.keys():
        if key.startswith("crsetup_"):
            upID = key[key.find("_") + 1:]
            sql = f"UPDATE questionaff SET examChapterRatio = {st.session_state[key]} WHERE ID = {upID}"
            execute_sql_and_commit(conn, cur, sql)
    st.success("章节权重更新成功")
    updateKeyAction("考试章节权重更新")


ANSWER_WIDGET_PREFIXES = ("moption_", "textAnswer_", "singleChosen_", "fibValue_", "radioChosen_")


def invalidateExamPaper():
    """换卷/重新生成题库时清空答卷缓存与待下库队列"""
    st.session_state.pop(K.examRowsCache, None)
    st.session_state.pop(K.paramCache, None)
    st.session_state.pop(K.aiOptionCache, None)
    st.session_state.pop(K.favCache, None)
    st.session_state[K.examAnswers] = {}
    st.session_state[K.dirtyAnswerQid] = None
    st.session_state[K.lastStudyQid] = None


def cachedParam(paramName):
    """考试期间缓存考站参数, 避免每次 fragment 重跑都查 setup_ 表"""
    cache = st.session_state.get(K.paramCache)
    if cache is None:
        cache = {}
        st.session_state[K.paramCache] = cache
    key = (st.session_state[K.StationCN], paramName)
    if key not in cache:
        cache[key] = getParam(paramName, st.session_state[K.StationCN])
    return cache[key]


def getExamAIOptions():
    """练习模式的大模型下拉选项: 缓存一次, 模型切换后由 updateAIModelSetting 失效"""
    cache = st.session_state.get(K.aiOptionCache)
    if cache is not None:
        return cache[0], cache[1]
    AIOption, AIOptionIndex = [], 0
    sql = f"SELECT paramName, param from setup_{st.session_state[K.StationCN]} where paramType = 'others' and paramName like '%大模型' order by ID"
    for index, value in enumerate(execute_sql(cur, sql) or []):
        AIOption.append(value[0])
        if value[1] == 1:
            AIOptionIndex = index
    st.session_state[K.aiOptionCache] = (AIOption, AIOptionIndex)
    return AIOption, AIOptionIndex


def getExamRows(force=False):
    """整卷缓存: fragment 每次重跑不再 SELECT 全表"""
    table = st.session_state[K.examFinalTable]
    cache = st.session_state.get(K.examRowsCache)
    if force or not cache or cache.get("table") != table:
        # 存成 list: 后续解析保存/删除要在缓存里原地替换某一题
        rows = list(execute_sql(cur, "SELECT * from " + table + " order by ID") or [])
        cache = {"table": table, "rows": rows}
        st.session_state[K.examRowsCache] = cache
        st.session_state[K.examAnswers] = {}
        for each in rows:
            if each[6] not in (None, ""):
                st.session_state[K.examAnswers][int(each[0])] = str(each[6])
    return cache["rows"]


def updateCachedAnalysis(qid, analysisText):
    """AI 解析保存/删除后同步回整卷缓存, 否则切题回来读到的还是保存前的旧解析"""
    cache = st.session_state.get(K.examRowsCache)
    if not cache:
        return
    rows = list(cache.get("rows") or [])
    for index, each in enumerate(rows):
        if int(each[0]) == int(qid):
            merged = list(each)
            merged[5] = "" if analysisText is None else analysisText
            rows[index] = merged
            break
    cache["rows"] = rows
    st.session_state[K.examRowsCache] = cache


def effectiveAnswer(row):
    """内存答案优先于库内答案, 保证作答后统计/答题卡立即正确"""
    answers = st.session_state.get(K.examAnswers) or {}
    saved = answers.get(int(row[0]))
    if saved is not None:
        return str(saved)
    return "" if row[6] is None else str(row[6])


def rowWithAnswer(row):
    merged = list(row)
    merged[6] = effectiveAnswer(row)
    return merged


def recordAnswer(qid, answerText):
    """作答只写内存并标记待下库, 由切题/交卷统一 flush"""
    answers = st.session_state.get(K.examAnswers)
    if answers is None:
        answers = {}
        st.session_state[K.examAnswers] = answers
    answers[int(qid)] = "" if answerText is None else str(answerText)
    st.session_state[K.answer] = answers[int(qid)]
    st.session_state[K.dirtyAnswerQid] = int(qid)


def flushPendingAnswer():
    """把待下库的答案写入 exam_final_ 表(切题/交卷时调用)"""
    qid = st.session_state.get(K.dirtyAnswerQid)
    if qid is None:
        return
    answers = st.session_state.get(K.examAnswers) or {}
    st.session_state[K.dirtyAnswerQid] = None
    st.session_state[K.answer] = str(answers.get(int(qid), ""))
    updateAnswer(qid)


def updateAnswer(userQuesID):
    # 注意: 不能用 @st.fragment 装饰, fragment 回调会延后到主脚本之后执行, 导致统计慢一拍
    sql = f"UPDATE {st.session_state[K.examFinalTable]} set userAnswer = %s, userName = {st.session_state[K.userName]} where ID = {userQuesID}"
    execute_sql_and_commit(conn, cur, sql, (str(st.session_state[K.answer]),))
    sql = f"SELECT Question, qAnswer, qType, userAnswer, userName, qOption, qAnalysis, SourceType from {st.session_state[K.examFinalTable]} where ID = {userQuesID}"
    judTable = execute_sql(cur, sql)[0]
    if judTable[1] == judTable[3]:
        sql = f"UPDATE morepractise set WrongTime = WrongTime - 1 where Question = '{judTable[0]}' and qType = '{judTable[2]}' and userName = {judTable[4]}"
        execute_sql_and_commit(conn, cur, sql)
        sql = f"UPDATE users set userRanking = userRanking + 1 where userName = {st.session_state[K.userName]}"
        execute_sql_and_commit(conn, cur, sql)
        #st.session_state[K.tooltipColor] = "#ed872d"
    else:
        sql = f"SELECT ID from morepractise where Question = '{judTable[0]}' and qType = '{judTable[2]}' and userName = {judTable[4]}"
        if execute_sql(cur, sql):
            sql = f"UPDATE morepractise set WrongTime = WrongTime + 1, userAnswer = '{judTable[3]}' where Question = '{judTable[0]}' and qType = '{judTable[2]}' and userName = {judTable[4]} and trainingID <> '{st.session_state[K.trainingID]}'"
            execute_sql_and_commit(conn, cur, sql)
        else:
            sql = f"INSERT INTO morepractise(Question, qOption, qAnswer, qType, qAnalysis, userAnswer, userName, WrongTime, StationCN, SourceType, trainingID) VALUES('{judTable[0]}', '{judTable[5]}', '{judTable[1]}', '{judTable[2]}', '{judTable[6]}', '{judTable[3]}', {judTable[4]}, 1, '{st.session_state[K.StationCN]}', '{judTable[7]}', '{st.session_state[K.trainingID]}')"
            execute_sql_and_commit(conn, cur, sql)
        #st.session_state[K.tooltipColor] = "#8581d9"
    execute_sql_and_commit(conn, cur, sql="DELETE from morepractise where WrongTime < 1")


@st.dialog("考试成绩")
def score_dialog(userScore, passScore, correctCount, wrongCount):
    examDate = int(time.mktime(time.strptime(time.strftime("%Y-%m-%d %H:%M:%S", time.localtime()), "%Y-%m-%d %H:%M:%S")))
    if userScore >= passScore:
        flagPass = 1
    else:
        flagPass = 0
    st.write(f"考生ID:  {st.session_state[K.userName]}")
    st.write(f"考生姓名: {st.session_state[K.userCName]}")
    st.write(f"考试时间: {time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(examDate))}")
    st.divider()
    st.subheader(f"考试成绩: {userScore} 分 / 合格分数线为 {passScore} 分")
    st.write(f"答对题目数: :green[{correctCount} 题]　答错题目数: :red[{wrongCount} 题]（含未作答）")
    if flagPass == 1:
        st.subheader("考试结果: :blue[通过] 👏")
        st.balloons()
    else:
        st.subheader("考试结果: :red[未通过] 🤪")
        st.snow()
    if st.session_state[K.examType] == "training":
        st.write("练习模式成绩不计入记录")
    if st.session_state[K.examType] == "exam" and st.session_state[K.calcScore]:
        sql = "INSERT INTO examresult(userName, userCName, examScore, examDate, examPass, examName) VALUES(" + str(st.session_state[K.userName]) + ", '" + st.session_state[K.userCName] + "', " + str(userScore) + ", " + str(examDate) + ", " + str(flagPass) + ", '" + st.session_state[K.examName] + "')"
        execute_sql_and_commit(conn, cur, sql)
    st.session_state[K.calcScore] = False
    buttonScore = st.button("确定")
    if buttonScore:
        st.session_state[K.delExam] = True
        if st.session_state[K.examType] == "exam" and st.session_state[K.calcScore]:
            logout()
        else:
            st.rerun(scope="app")


def calcScore():
    # 交卷前把内存里的最后一题答案落库, 否则算分读不到
    flushPendingAnswer()
    st.session_state[K.examStartTime] = int(time.time())
    st.session_state[K.confirmSubmit] = True
    st.session_state[K.curQues] = 0
    st.session_state[K.flagCompleted] = False
    flagUseAIFIB = bool(getParam("使用大模型评判错误的填空题答案", st.session_state[K.StationCN]))
    quesScore = getParam("单题分值", st.session_state[K.StationCN])
    passScore = getParam("合格分数线", st.session_state[K.StationCN])
    userScore = 0
    correctCount = 0
    sql = f"SELECT qAnswer, qType, userAnswer, Question, qOption, qAnalysis, userName, SourceType from {st.session_state[K.examFinalTable]} where userName = {st.session_state[K.userName]} order by ID"
    rows = execute_sql(cur, sql)
    # 练习模式按照生成试题的80%作为合格分线, 考试模式读取管理员设置的分数线
    if st.session_state[K.examType] == "training":
        passScore = int(len(rows) * quesScore * 0.8)
    for row in rows:
        # [使用大模型评判错误的填空题答案] 该模块不稳定, 强制不使用
        flagAIScore = False
        if row[0].replace(" ", "").lower() == row[2].replace(" ", "").lower():
            correctCount += 1
            userScore += quesScore
            sql = f"UPDATE users set userRanking = userRanking + 1 where userName = {st.session_state[K.userName]}"
            execute_sql_and_commit(conn, cur, sql)
            sql = f"SELECT ID from morepractise where Question = '{row[3]}' and qType = '{row[1]}' and userName = {row[6]}"
            if execute_sql(cur, sql):
                sql = f"UPDATE morepractise set WrongTime = WrongTime - 1 where Question = '{row[3]}' and qType = '{row[1]}' and userName = {row[6]}"
                execute_sql_and_commit(conn, cur, sql)
            execute_sql_and_commit(conn, cur, sql="DELETE from morepractise where WrongTime < 1")
        else:
            if row[1] == "填空题":
                if flagUseAIFIB:
                    fibQues = row[3]
                    fibQues2 = row[3]
                    userAP = row[2].split(";")
                    quesAP = row[0].split(";")
                    if fibQues.count("()") == len(userAP):
                        #st.toast("正在使用 :red[通义千问大模型] 对答案进行分析, 请稍等...")
                        for index, value in enumerate(userAP):
                            b1 = fibQues.find("()")
                            c1 = fibQues2.find("()")
                            if b1 != -1:
                                fibQues = f"{fibQues[:b1]}({value}){fibQues[b1 + 2:]}"
                                fibQues2 = f"{fibQues2[:c1]}({quesAP[index]}){fibQues2[c1 + 2:]}"
                        fibAI = tongyi_AI_fib(fibQues, fibQues2)
                        if fibAI != "" and fibAI.find("无法直接回答") == -1 and fibAI.find("尚未查询") == -1 and fibAI.find("我不确定您想要表达什么意思") == -1 and fibAI.find("由于信息不足，无法给出准确答案") == -1 and fibAI.find("无法确定正确答案") == -1 and fibAI.find("无法提供准确答案") == -1:
                            if st.session_state[K.debug]:
                                print(f"debug: [{row[3]}] [Q:{row[0]} / A:{row[2]}] / A.I.判断: [{fibAI}]")
                            if fibAI == "正确":
                                correctCount += 1
                                userScore += quesScore
                                sql = f"UPDATE users set userRanking = userRanking + 1 where userName = {st.session_state[K.userName]}"
                                execute_sql_and_commit(conn, cur, sql)
                                flagAIScore = True
                            else:
                                flagAIScore = False
                    else:
                        st.error("⚠️ 试题或是答案数量不匹配, 请检查")
            if not flagAIScore:
                sql = f"SELECT ID from morepractise where Question = '{row[3]}' and qType = '{row[1]}' and userName = {row[6]}"
                if not execute_sql(cur, sql):
                    sql = f"INSERT INTO morepractise(Question, qOption, qAnswer, qType, qAnalysis, userAnswer, userName, WrongTime, StationCN, SourceType, trainingID) VALUES('{row[3]}', '{row[4]}', '{row[0]}', '{row[1]}', '{row[5]}', '{row[2]}', {row[6]}, 1, '{st.session_state[K.StationCN]}', '{row[7]}', '{st.session_state[K.trainingID]}')"
                    execute_sql_and_commit(conn, cur, sql)
                else:
                    sql = f"UPDATE morepractise set WrongTime = WrongTime + 1, userAnswer = '{row[2]}' where Question = '{row[3]}' and qType = '{row[1]}' and userName = {row[6]} and trainingID <> '{st.session_state[K.trainingID]}'"
                    execute_sql_and_commit(conn, cur, sql)
    wrongCount = len(rows) - correctCount
    if st.session_state[K.calcScore]:
        score_dialog(userScore, passScore, correctCount, wrongCount)


def updateOptionAnswer(chosenID, chosen, option):
    for index, value in enumerate(option):
        if chosen == value:
            recordAnswer(chosenID, index)
            break


def updateSingleAnswer(chosenID, option, widgetKey):
    """单选题作答回调: 只记内存, 切题/交卷时才下库(避免每次点击都写库拖慢重绘)"""
    chosen = st.session_state.get(widgetKey)
    if chosen is None:
        return
    for index, value in enumerate(option):
        if chosen == value:
            recordAnswer(chosenID, index)
            break


def updateRadioAnswer(chosenID, radio_num):
    """判断题作答回调: 只记内存"""
    chosen = st.session_state.get(radio_num)
    if chosen is None:
        return
    st.session_state[K.radioCompleted] = True
    recordAnswer(chosenID, 1 if "正确" in str(chosen) else 0)


def updateMOptionAnswer(row):
    """多选题作答回调: 只收集当前题目的勾选状态, 避免跨题串答案"""
    prefix = f"moption_{row[0]}_"
    mpAnswerPack = []
    for key in list(st.session_state.keys()):
        if key.startswith(prefix) and st.session_state[key]:
            indexText = key[len(prefix):]
            if indexText.isdigit():
                mpAnswerPack.append(int(indexText))
    mpAnswerPack.sort()
    recordAnswer(row[0], ";".join(str(each) for each in mpAnswerPack))


def delQuestion(delQuesRow):
    delTablePack = ["questions", "commquestions", "morepractise", "favques"]
    for delTable in delTablePack:
        sql = f"DELETE from {delTable} where Question = '{delQuesRow[1]}' and qOption = '{delQuesRow[2]}' and qType = '{delQuesRow[4]}'"
        execute_sql_and_commit(conn, cur, sql)
    updateKeyAction(f"删除试题: {delQuesRow[1]}")


def updateStudyInfo(studyRow):
    # 遍历题目和公共题目
    for each in ["questions", "commquestions"]:
        # 如果是题目
        if each == "questions":
            # 构建查询SQL语句
            sql = f"SELECT ID, chapterName from {each} where Question = '{studyRow[1]}' and qType = '{studyRow[4]}' and StationCN = '{st.session_state[K.StationCN]}'"
        # 如果是公共题目
        elif each == "commquestions":
            # 构建查询SQL语句
            sql = f"SELECT ID, '公共题库' from {each} where Question = '{studyRow[1]}' and qType = '{studyRow[4]}'"
        # 其他情况
        else:
            # SQL语句为空
            sql = ""
        # 执行SQL语句
        studyResult = execute_sql(cur, sql)
        # 如果查询结果不为空
        if studyResult:
            # 构建查询SQL语句
            sql = f"SELECT ID from studyinfo where cid = {studyResult[0][0]} and questable = '{each}' and userName = {st.session_state[K.userName]} and chapterName = '{studyResult[0][1]}'"
            # 如果查询结果为空
            if not execute_sql(cur, sql):
                # 构建插入SQL语句
                sql = f"INSERT INTO studyinfo(cid, questable, userName, userCName, chapterName, startTime) VALUES({studyResult[0][0]}, '{each}', {st.session_state[K.userName]}, '{st.session_state[K.userCName]}', '{studyResult[0][1]}', {int(time.time())})"
                # 执行SQL语句并提交
                execute_sql_and_commit(conn, cur, sql)


def delFavQues(favRow):
    sql = f"DELETE from favques where Question = '{favRow[1]}' and userName = {st.session_state[K.userName]} and qType = '{favRow[4]}' and StationCN = '{st.session_state[K.StationCN]}'"
    execute_sql_and_commit(conn, cur, sql)
    st.session_state.pop(K.favCache, None)
    st.toast("已从关注题集中删除")


def addFavQues(favRow):
    sql = f"SELECT ID from favques where Question = '{favRow[1]}' and userName = {st.session_state[K.userName]} and StationCN = '{st.session_state[K.StationCN]}'"
    if not execute_sql(cur, sql):
        sql = f"INSERT INTO favques(Question, qOption, qAnswer, qType, qAnalysis, userName, StationCN, SourceType) VALUES('{favRow[1]}', '{favRow[2]}', '{favRow[3]}', '{favRow[4]}', '{favRow[5]}', {st.session_state[K.userName]}, '{st.session_state[K.StationCN]}', '{favRow[8]}')"
        execute_sql_and_commit(conn, cur, sql)
        st.session_state.pop(K.favCache, None)
        st.toast("已添加到关注题集")


def exam(row):
    # 注意: 不能加 @st.fragment。fragment 只会重跑题目区, 外层的答题统计/答题卡不会刷新
    option, AIModelName, AIOption, AIOptionIndex = [], "", [], 0
    AIModel, AIModelThinking = "", False
    st.session_state[K.answer] = ""
    cleanStaleAnswerKeys(row[0])
    flagAIUpdate = bool(cachedParam("A.I.答案解析更新至题库"))
    if st.session_state[K.examType] == "training":
        # 大模型列表只在练习模式用得到, 且缓存一次(否则每次作答都要多跑一条 SQL)
        AIOption, AIOptionIndex = getExamAIOptions()
    if row[4] == "填空题":
        reviseQues = row[1].replace("(", ":red[ ( _ ]").replace(")", ":red[ _ _ ) ]").strip()
    else:
        reviseQues = row[1].replace("( )", "").strip()
    standardAnswer = getStandardAnswer(row)
    # 只在切换到新题时记录学习痕迹: 每次 fragment 重跑都写库会拖慢作答
    if st.session_state[K.examType] != "exam" and st.session_state.get(K.lastStudyQid) != row[0]:
        st.session_state[K.lastStudyQid] = row[0]
        updateStudyInfo(row)
    st.markdown(f"##### 第{row[0]}题 :green[{reviseQues}]")
    acol = st.columns(2)
    if st.session_state[K.userType] == "admin" and st.session_state[K.examType] != "exam" and st.session_state[K.debug]:
        addFavIndex = 1
        buttonConfirm = acol[0].button("⚠️ 从所有题库中删除此题", type="primary")
        if buttonConfirm:
            st.button("确认删除", type="secondary", on_click=delQuestion, args=(row,))
    else:
        addFavIndex = 0
    if st.session_state[K.examType] == "training":
        # 是否已收藏按题缓存: 每次作答都查一次 favques 会拖慢重绘
        favCache = st.session_state.get(K.favCache)
        if favCache is None:
            favCache = {}
            st.session_state[K.favCache] = favCache
        favKey = (row[1], st.session_state[K.userName])
        if favKey not in favCache:
            sql = f"SELECT ID from favques where Question = '{row[1]}' and userName = {st.session_state[K.userName]} and StationCN = '{st.session_state[K.StationCN]}'"
            favCache[favKey] = bool(execute_sql(cur, sql))
        if favCache[favKey]:
            acol[addFavIndex].button(label="", icon=":material/heart_minus:", on_click=delFavQues, args=(row,), help="从关注题集中删除")
        else:
            acol[addFavIndex].button(label="", icon=":material/heart_plus:", on_click=addFavQues, args=(row,), help="添加到关注题集")
    st.write(f":red[本题为{row[4]}]:")
    if row[4] == '单选题':
        for index, value in enumerate(row[2].replace("；", ";").split(";")):
            value = value.replace("\n", "").replace("\t", "").strip()
            option.append(f"{chr(65 + index)}. {value}")
        savedAnswer = "" if row[6] is None else str(row[6]).strip()
        singleKey = f"singleChosen_{row[0]}"
        st.radio(" ", option, index=int(savedAnswer) if savedAnswer != "" else None, key=singleKey,
                 on_change=updateSingleAnswer, args=(row[0], option, singleKey,),
                 label_visibility="collapsed", horizontal=True)
    elif row[4] == '多选题':
        for index, value in enumerate(row[2].replace("；", ";").split(";")):
            value = value.replace("\n", "").replace("\t", "").strip()
            option.append(f"{chr(65 + index)}. {value}")
        if row[6] != "" and row[6] is not None:
            orgOption = row[6].replace("；", ";").split(";")
        else:
            orgOption = []
        for index, value in enumerate(option):
            st.checkbox(f"{value}", value=str(index) in orgOption, key=f"moption_{row[0]}_{index}",
                        on_change=updateMOptionAnswer, args=(row,))
    elif row[4] == '判断题':
        option = ["A. 正确", "B. 错误"]
        savedRadio = "" if row[6] is None else str(row[6]).strip()
        # 单一 key + index 控制选中态: 原来答题后换 key 会让控件重新挂载并闪烁
        radioKey = f"radioChosen_{row[0]}"
        st.radio(" ", option, index=(int(savedRadio) ^ 1) if savedRadio != "" else None, key=radioKey,
                 on_change=updateRadioAnswer, args=(row[0], radioKey,),
                 label_visibility="collapsed", horizontal=True)
    elif row[4] == '填空题':
        savedText = "" if row[6] is None else row[6]
        orgOption = savedText.replace("；", ";").split(";") if savedText != "" else []
        blankCount = row[1].count("()")
        if blankCount <= 1:
            # 单空: 失焦即保存, 不会打断输入
            st.text_input(
                label=" ",
                value=orgOption[0] if orgOption else "",
                key=f"textAnswer_{row[0]}_0",
                placeholder="请输入括号内的内容",
                label_visibility="collapsed",
                on_change=updateTA,
                args=(row[0],),
            )
        else:
            # 多空: 用 form 一次性保存。逐个 on_change 会在切换焦点时触发 rerun 重建输入框, 丢失正在输入的内容
            with st.form(key=f"fibForm_{row[0]}"):
                blankValues = []
                for i in range(blankCount):
                    blankValues.append(
                        st.text_input(
                            label=" ",
                            value=orgOption[i] if i < len(orgOption) else "",
                            key=f"fibValue_{row[0]}_{i}",
                            placeholder=f"请输入第{i + 1}个括号内的内容",
                            label_visibility="collapsed",
                        )
                    )
                formSaved = st.form_submit_button("保存本题答案")
            if formSaved:
                recordAnswer(row[0], ";".join(str(v).strip() for v in blankValues))
                st.toast(f"第{row[0]}题答案已保存")
    if st.session_state[K.examType] == "training":
        canManageAnalysis = st.session_state[K.userType] in ("admin", "supervisor")
        sourceTable = str(row[9]).strip() if len(row) > 9 else ""
        sourceID = row[10] if len(row) > 10 else 0
        analysisKey = analysis_state_key(row)
        if K.deleted_analysis_keys not in st.session_state:
            st.session_state[K.deleted_analysis_keys] = set()
        existingAnalysis = "" if analysisKey in st.session_state[K.deleted_analysis_keys] else row[5]
        ensureAIModelSubParams()
        providerOptions = [
            {"label": "千问", "family": "通义千问", "provider": "通义千问大模型", "subParam": "千问解析模式", "subs": [
                {"label": "Max", "model": "qwen-max", "thinking": False, "value": 0},
                {"label": "推理", "model": "qwen3.8-max", "thinking": True, "value": 1},
            ]},
            {"label": "Kimi", "family": "Kimi", "provider": "Kimi大模型", "subParam": "", "subs": [
                {"label": "", "model": "kimi-k3.1-pro", "thinking": False, "value": 0},
            ]},
            {"label": "DeepSeek", "family": "DeepSeek", "provider": "DeepSeek大模型", "subParam": "DeepSeek解析模式", "subs": [
                {"label": "Flash", "model": "deepseek-flash", "thinking": False, "value": 0},
                {"label": "Pro", "model": "deepseek-v4-pro", "thinking": True, "value": 1},
            ]},
        ]

        savedProvider = AIOption[AIOptionIndex] if AIOption else "通义千问大模型"
        savedProviderIndex = {"通义千问大模型": 0, "Kimi大模型": 1, "DeepSeek大模型": 2}.get(savedProvider, 0)

        # 用原生 st.segmented_control: sac.segmented 是 iframe 组件, 切换时整块重挂会闪一下
        providerLabels = [item["label"] for item in providerOptions]
        if K.aiProviderChoice not in st.session_state:
            st.session_state[K.aiProviderChoice] = providerLabels[savedProviderIndex]
        col1, col2 = st.columns(2)
        with col1:
            providerChoice = st.segmented_control(
                "A.I.解析模型",
                options=providerLabels,
                key="aiProviderChoice",
            )
        if not providerChoice or providerChoice not in providerLabels:
            providerChoice = st.session_state[K.aiProviderChoice]
        selectedProviderIndex = providerLabels.index(providerChoice)
        selectedProvider = providerOptions[selectedProviderIndex]

        # 首次进入某厂商时写死默认子模型(千问=Max、DeepSeek=Flash、Kimi=默认), 之后本次会话内保留用户改动
        appliedProviderIndex = st.session_state.get(K.ai_applied_provider_index, None)

        with col2:
            subLabels = [item["label"] or "默认" for item in selectedProvider["subs"]]
            subKey = f"aiSubChoice_{selectedProvider['label']}"
            if subKey not in st.session_state:
                st.session_state[subKey] = subLabels[0]
            # 只有单模式(Kimi)时不渲染该控件: 两列同行, 右侧留空不会改变行高
            subChoice = None
            if len(subLabels) > 1:
                subChoice = st.segmented_control(
                    "模式",
                    options=subLabels,
                    key=subKey,
                )
        if not subChoice or subChoice not in subLabels:
            subChoice = st.session_state[subKey]
        selectedSubIndex = subLabels.index(subChoice)
        selectedSub = selectedProvider["subs"][selectedSubIndex]
        AIModelLabel = selectedProvider["label"] + ((" " + selectedSub["label"]) if selectedSub["label"] else "")
        AIModelFamily = selectedProvider["family"]
        AIModelValue = selectedSub["model"]
        AIModelThinking = selectedSub["thinking"]

        appliedSubIndex = st.session_state.get(K.ai_applied_sub_index, None)
        if canManageAnalysis and (
            selectedProviderIndex != appliedProviderIndex or selectedSubIndex != appliedSubIndex
        ):
            updateAIModelSetting(
                selectedProvider["provider"],
                selectedProvider["subParam"],
                selectedSub["value"],
            )
            st.session_state[K.ai_applied_provider_index] = selectedProviderIndex
            st.session_state[K.ai_applied_sub_index] = selectedSubIndex

        with col1:
            if existingAnalysis:
                buttonAnalysis = st.button("显示答案解析")
            else:
                buttonAnalysis = st.button("A.I.解析并保存" if canManageAnalysis else "A.I.临时解析")
        with col2:
            buttonDelAnalysis = st.button("删除本题答案解析") if canManageAnalysis else False

        lastAnalysis = st.session_state.get(K.last_ai_analysis)
        if (
            lastAnalysis
            and str(lastAnalysis.get("qid", "")) == str(row[0])
            and lastAnalysis.get("sourceID") == sourceID
        ):
            st.info("以下为刚才生成的 AI 解析。")
            st.subheader(
                f"标准答案：{lastAnalysis.get('standardAnswer', standardAnswer)}　｜　"
                f"A.I.解析答案：{lastAnalysis.get('aiAnswer', '未提供')}",
                divider="gray",
            )
            st.markdown(lastAnalysis.get("analysis", ""))
            if st.button("收起本次解析"):
                st.session_state.pop(K.last_ai_analysis, None)
                st.rerun(scope="fragment")

        if buttonAnalysis and existingAnalysis:
            st.subheader(f"标准答案：{standardAnswer}", divider="gray")
            st.markdown(existingAnalysis)
        elif buttonAnalysis and AIModelFamily:
            with st.spinner(f"正在使用 {AIModelLabel} 生成解析..."):
                analysisResult = aiAnalysisJson_AI(
                    row[1], option, row[4], standardAnswer,
                    qid=row[0], existingAnalysis=existingAnalysis,
                    AIModelName=AIModelFamily, useModel=AIModelValue, thinking=AIModelThinking,
                )
            if analysisResult.get("_error"):
                st.error(analysisResult["_error"])
            else:
                analysisText = analysisResult.get("analysisMarkdown", "")
                aiAnswer = analysisResult.get("conclusionAnswer", "")
                answerOk = is_answer_consistent(aiAnswer, standardAnswer, row[4])
                if not canManageAnalysis:
                    st.info("以下内容由 AI 临时生成，仅供学习参考，不会保存到题库。")
                if not answerOk:
                    st.warning("提示：本次 AI 分析与题库标准答案不一致，请以题库标准答案为准。")
                elif "【答案存疑】" in analysisText or analysisResult.get("answerCheck") == "存疑":
                    st.info("AI 对题库答案提出了疑问，但本次结论答案与题库标准答案一致，按规则可保存。")

                st.subheader(
                    f"标准答案：{standardAnswer}　｜　A.I.解析答案：{aiAnswer}",
                    divider="gray",
                )
                st.markdown(analysisText)

                if canManageAnalysis and flagAIUpdate and answerOk and row[4] != "简答题":
                    if sourceTable and sourceID:
                        if save_question_analysis(sourceTable, sourceID, analysisText, AIModelLabel):
                            savedAnalysis = get_question_analysis(sourceTable, sourceID)
                            execute_sql_and_commit(
                                conn, cur,
                                f"UPDATE {st.session_state[K.examFinalTable]} SET qAnalysis = %s WHERE ID = %s",
                                (savedAnalysis, row[0]),
                            )
                            updateCachedAnalysis(row[0], savedAnalysis)
                            if K.deleted_analysis_keys in st.session_state:
                                st.session_state[K.deleted_analysis_keys].discard(analysisKey)
                            st.session_state[K.last_ai_analysis] = {
                                "qid": row[0],
                                "sourceID": sourceID,
                                "standardAnswer": standardAnswer,
                                "aiAnswer": aiAnswer,
                                "analysis": savedAnalysis,
                                "model": AIModelLabel,
                            }
                            st.toast("A.I.答案解析内容已更新至题库")
                        else:
                            st.warning("题库中已有人工解析，AI 解析未覆盖。")
                    else:
                        st.warning("当前题目缺少来源信息，AI 解析未入库。")
                elif canManageAnalysis and row[4] == "简答题" and answerOk:
                    st.info("简答题不自动入库，如需保存请由管理员人工确认。")
        if buttonDelAnalysis:
            delAnalysis(row)
        lastAnalysis = st.session_state.get(K.last_ai_analysis)
        if lastAnalysis and str(lastAnalysis.get("qid", "")) != str(row[0]):
            st.session_state.pop(K.last_ai_analysis, None)
    st.session_state[K.curQues] = row[0]


def analysis_state_key(row):
    sourceTable = str(row[9]).strip() if len(row) > 9 else ""
    sourceID = row[10] if len(row) > 10 else 0
    if sourceTable and sourceID:
        return f"{sourceTable}:{sourceID}"
    return f"qid:{row[0]}"


def delAnalysis(row):
    if st.session_state[K.userType] not in ("admin", "supervisor"):
        st.warning("普通用户不能删除题库解析")
        return
    sourceTable = str(row[9]).strip() if len(row) > 9 else ""
    sourceID = row[10] if len(row) > 10 else 0
    if not sourceTable or not sourceID:
        st.warning("当前题目缺少来源信息，无法删除解析")
        return
    if delete_question_analysis(sourceTable, sourceID):
        execute_sql_and_commit(
            conn, cur,
            f"UPDATE {st.session_state[K.examFinalTable]} SET qAnalysis = '' WHERE ID = %s",
            (row[0],),
        )
        updateCachedAnalysis(row[0], "")
        analysisKey = analysis_state_key(row)
        if K.deleted_analysis_keys not in st.session_state:
            st.session_state[K.deleted_analysis_keys] = set()
        st.session_state[K.deleted_analysis_keys].add(analysisKey)
        lastAnalysis = st.session_state.get(K.last_ai_analysis)
        if lastAnalysis and str(lastAnalysis.get("qid", "")) == str(row[0]):
            st.session_state.pop(K.last_ai_analysis, None)
        st.info("本题解析已删除")


def manualFIB(rowID):
    fibAI = ""
    sql = f"SELECT Question, qAnswer, userAnswer from {st.session_state[K.examFinalTable]} where ID = {rowID}"
    fibRow = execute_sql(cur, sql)[0]
    fibQues = fibRow[0]
    userAP = fibRow[2].split(";")
    qAP = fibRow[1].split(";")
    if len(qAP) == len(userAP):
        for each in qAP:
            b1 = fibQues.find("()")
            if b1 != -1:
                fibQues = f"{fibQues[:b1]}({each}){fibQues[b1 + 2:]}"
        fibAI = tongyi_AI_fib(userAP, fibQues)

    return fibAI


def getStandardAnswer(qRow):
    radioOption, standardAnswer = ["A", "B", "C", "D", "E", "F", "G", "H"], ""
    if qRow[4] == "单选题" or qRow[4] == "多选题":
        orgOption = qRow[3].replace("；", ";").split(";")
        for value in orgOption:
            standardAnswer = standardAnswer + radioOption[int(value)] + ", "
    elif qRow[4] == "判断题":
        if qRow[3] == "1":
            standardAnswer = "正确"
        else:
            standardAnswer = "错误"
    elif qRow[4] == "填空题":
        standardAnswer = qRow[3].replace("；", ";").replace(";", ", ")
    if standardAnswer.endswith(", "):
        standardAnswer = standardAnswer[:-2]

    return standardAnswer


def updateTA(qid):
    """填空题作答回调: 只收集当前题目的输入内容, 并用题目 ID 写库"""
    prefix = f"textAnswer_{qid}_"
    textAnswerPack = []
    for key in list(st.session_state.keys()):
        if key.startswith(prefix):
            indexText = key[len(prefix):]
            if indexText.isdigit():
                textAnswerPack.append([int(indexText), st.session_state[key]])
    textAnswerPack.sort()
    recordAnswer(qid, ";".join(str(each[1]) for each in textAnswerPack))


def clearAnswerWidgetState():
    """重新生成题库时清理全部答题控件状态, 防止跨卷残留"""
    for key in list(st.session_state.keys()):
        if key.startswith(ANSWER_WIDGET_PREFIXES):
            del st.session_state[key]
    invalidateExamPaper()


def cleanStaleAnswerKeys(qid):
    """只保留当前题目的答题控件状态, 其余在切题渲染时释放, 避免跨题串答案"""
    currentQid = str(qid)
    for key in list(st.session_state.keys()):
        if not key.startswith(ANSWER_WIDGET_PREFIXES):
            continue
        if f"_{currentQid}_" in key or key.endswith(f"_{currentQid}"):
            continue
        del st.session_state[key]


def changeCurQues(step, cQuesCount):
    # 切题前把当前答案落库, 这样作答本身可以零写库
    flushPendingAnswer()
    st.session_state[K.curQues] += step
    if st.session_state[K.curQues] < 1:
        st.session_state[K.curQues] = 1
    elif st.session_state[K.curQues] > cQuesCount:
        st.session_state[K.curQues] = cQuesCount


def quesGoto():
    chosen = st.session_state.get(K.chosenID)
    if chosen is None:
        return
    qid = chosen
    if isinstance(qid, str):
        digits = re.sub(r"[^0-9]", "", qid)
        qid = int(digits) if digits else None
    if qid is None:
        return
    flushPendingAnswer()
    st.session_state[K.goto] = True
    st.session_state[K.curQues] = int(qid)


_COUNTDOWN_TEMPLATE_CACHE = {}


def loadCountdownTemplate(countdownType):
    """倒计时 HTML 模板只从磁盘读一次, 避免每次 fragment 重跑都做文件 IO"""
    if countdownType in _COUNTDOWN_TEMPLATE_CACHE:
        return _COUNTDOWN_TEMPLATE_CACHE[countdownType]
    if countdownType == "Flip":
        text = open(f"{COMPONENTS}/Countdown-NoFlip.txt", "r", encoding="utf-8").read()
    elif countdownType == "Circle":
        text = open(f"{COMPONENTS}/Countdown-Circle.txt", "r", encoding="utf-8").read()
    else:
        text = ""
    _COUNTDOWN_TEMPLATE_CACHE[countdownType] = text
    return text


def renderExamCountdownBar():
    """答题区上方的倒计时条.

    只在主脚本(非 fragment)渲染: 作答时 fragment 重跑不会碰到它, iframe 不会被重新挂载,
    计时器也就不会"重置"。主脚本重跑(切场次/交卷弹窗等)时才用当下剩余秒数重建一次。
    """
    flagTime = bool(cachedParam("显示考试时间"))
    if st.session_state[K.examType] != "exam" and not flagTime:
        return
    examTimeLimit = int(cachedParam("考试时间") * 60)
    remainingTime = max(0, examTimeLimit - int(time.time() - st.session_state[K.examStartTime]))
    remindTimeText = loadCountdownTemplate("Circle")
    if remindTimeText == "":
        return
    cTime, cTip = st.columns([1, 5])
    with cTime:
        st.iframe(remindTimeText.replace("remindTime", f'"{remainingTime}"'), height=94)
    with cTip:
        st.caption(f":blue[当前场次:] {st.session_state[K.examName]}　|　:red[考试期间请勿刷新页面]")
        st.caption("剩余时间以左上角计时器为准，超时后系统将强制交卷。")


def displayTimeCountdown(answeredCount=None, unansweredCount=None):
    """答题区顶部统计 + 超时检查(倒计时 iframe 已移到 fragment 外的 renderExamCountdownBar)"""
    flagTime = bool(cachedParam("显示考试时间"))
    if st.session_state[K.examType] == "exam" or flagTime:
        examTimeLimit = int(cachedParam("考试时间") * 60)
        remainingTime = examTimeLimit - (int(time.time() - st.session_state[K.examStartTime]))
        if remainingTime < 0:
            if st.session_state[K.examType] == "exam":
                # 不能在这里直接 calcScore(): 本函数运行在答题区 fragment 内, 会在 fragment 内打开成绩弹窗
                st.session_state[K.calcScore] = True
                st.session_state[K.forceSubmit] = True
                st.rerun(scope="app")
            else:
                st.session_state[K.examStartTime] = int(time.time())
        elif remainingTime < 900:
            st.warning(f"⚠️ :red[考试剩余时间已不足{int(remainingTime / 60) + 1}分钟, 请抓紧时间完成考试!]")
    info1, info2, info3 = st.columns(3)
    if answeredCount is None or unansweredCount is None:
        # 统计走内存缓存, 不再每次重跑都查库
        rows = getExamRows()
        answeredCount = sum(1 for each in rows if effectiveAnswer(each) != "")
        unansweredCount = len(rows) - answeredCount
    info1.metric(label="已答题", value=answeredCount)
    info2.metric(label="未答题", value=unansweredCount)
    info3.metric(label="总题数", value=answeredCount + unansweredCount)
    style_metric_cards(border_left_color=st.session_state[K.tooltipColor])


def displaySmallTime():
    st.iframe(open(f"{COMPONENTS}/Clock-Small.txt", "r", encoding="utf-8").read(), height=34)


def displaySmallClock():
    st.iframe(open(f"{COMPONENTS}/Clock-Number.txt", "r", encoding="utf-8").read(), height=30)


@st.fragment
def displayVisitCounter():
    sql = "SELECT pyLM from verinfo where pyFile = 'visitcounter'"
    visitcount = execute_sql(cur, sql)[0][0]
    countScript = (open(f"{COMPONENTS}/FlipNumber.txt", "r", encoding="utf-8").read()).replace("visitcount", str(visitcount))
    st.iframe(countScript, height=40)


@st.fragment
def displayVisitCounter_static():
    sql = "SELECT pyLM from verinfo where pyFile = 'visitcounter'"
    visitcount = execute_sql(cur, sql)[0][0]
    sql = "SELECT COUNT(*) FROM users WHERE activeUser = 1"
    onlinecount = execute_sql(cur, sql)[0][0]

    # 生成徽章样式的访问计数器与在线人数
    visitBadge = badge(left_text='访  问  次  数', right_text=f'{visitcount}', right_color='brightgreen')
    onlineBadge = badge(left_text='在  线  人  数', right_text=f'{onlinecount}', right_color='blue')
    # 两个徽章横向居中并排, 在线人数在访问次数右边
    centered_and_scaled_badges = (
        "<div style='display: flex; justify-content: center; align-items: center; gap: 18px; transform: scale(1.3);'>"
        f"{visitBadge}{onlineBadge}</div>"
    )
    st.markdown(centered_and_scaled_badges, unsafe_allow_html=True)


_APP_VER_CACHE = None


def getAppVerInfo():
    """返回本次脚本重跑统一的版本信息 (verinfo, verLM, likeCM)。

    首次调用时刷新 pyMC 统计(updatePyFileinfo)并缓存结果,
    使侧边栏、主页、关于页的 building 显示保持一致。
    """
    global _APP_VER_CACHE
    if _APP_VER_CACHE is None:
        updatePyFileinfo()
        _APP_VER_CACHE = getVerInfo()
    return _APP_VER_CACHE


@st.fragment
def displayAppInfo(txt_height=400):
    infoStr = open(f"{COMPONENTS}/glowintext.txt", "r", encoding="utf-8").read()
    infoStr = infoStr.replace("软件名称", APPNAME_CN)
    verinfo, verLM, likeCM = getAppVerInfo()
    infoStr = infoStr.replace("软件版本", f"软件版本: {APP_VERSION} building {verinfo}")
    infoStr = infoStr.replace("更新时间", f"更新时间: {time.strftime('%Y-%m-%d %H:%M', time.localtime(verLM))}")
    #infoStr = infoStr.replace("用户评价", f"用户评价: {EMOJI[int(likeCM) - 1][0]} {likeCM} I feel {EMOJI[int(likeCM) - 1][1]}")
    update_type, update_content = get_update_content(f"{CHANGELOG_FILE}")
    infoStr = infoStr.replace("更新内容", f"更新内容: {update_type} - {update_content}")
    st.iframe(infoStr, height=txt_height)


@st.fragment
def displayAppInfo_static():
    st.markdown(f"<font face='微软雅黑' color=purple size=16><center>**{APPNAME_CN}**</center></font>", unsafe_allow_html=True)
    verinfo, verLM, likeCM = getAppVerInfo()
    st.markdown(f"<font face='微软雅黑' size=5><center>软件版本: {APP_VERSION} building {verinfo}</center></font>", unsafe_allow_html=True)
    st.markdown(f"<font face='微软雅黑' size=3><center>更新时间: {time.strftime('%Y-%m-%d %H:%M', time.localtime(verLM))}</center></font>", unsafe_allow_html=True)
    update_type, update_content = get_update_content(f"{CHANGELOG_FILE}")
    st.markdown(f"<font face='微软雅黑' color=blue size=4><center>更新内容: {update_type} - {update_content}</center></font>", unsafe_allow_html=True)


@st.fragment
def changelog():
    changelogInfo = open(f"{CHANGELOG_FILE}", "r", encoding="utf-8").read()
    st.markdown(changelogInfo)


@st.dialog("交卷")
def submit_dialog(prompt):
    st.write(f":red[**{prompt}**]")
    buttonSubmit = st.button("确定")
    buttonCancel = st.button("取消")
    if buttonSubmit:
        st.session_state[K.calcScore] = True
        st.rerun(scope="app")
    elif buttonCancel:
        st.session_state[K.calcScore] = False
        st.rerun(scope="app")


def buildSubmitPrompt():
    """交卷提示: 列出未作答的题号(走内存缓存, 不查库)"""
    rows2 = [each for each in getExamRows() if effectiveAnswer(each) == ""]
    if not rows2:
        return "你的所有题目均已作答, 确认交卷吗?"
    unanswered = ", ".join(str(r[0]) for r in rows2)
    return f"你没有作答的题为:第{unanswered}题, 请检查或直接交卷!"


@st.fragment
def renderExamArea():
    """答题区(统计/按钮/答题卡/题目)整体渲染: 作答只重绘本区, 不再触发整页 rerun"""
    # 整卷走缓存: 作答引起的 fragment 重跑不再重复 SELECT 全表
    rows = getExamRows()
    quesCount = len(rows)
    # 统计与答题卡数据先算好(全部来自缓存 + 内存答案), 无需等题目渲染完
    cardIDs = [each[0] for each in rows]
    typeMap = {each[0]: each[4] for each in rows}
    doneIDs = {each[0] for each in rows if effectiveAnswer(each) != ""}
    unansweredIDs = [str(each[0]) for each in rows if effectiveAnswer(each) == ""]
    cpCount = len(doneIDs)
    # 统计就地渲染: 原来用 st.empty() 占位再回填, 会让顶部先塌陷后展开, 观感就像整块在刷新
    displayTimeCountdown(cpCount, quesCount - cpCount)
    qcol1, qcol2, qcol3, qcol4 = st.columns(4)
    preButton, nextButton, submitButton = False, False, False
    #st.write(f"Cur:{st.session_state[K.curQues]} Comp:{st.session_state[K.flagCompleted]}")
    if st.session_state[K.flagCompleted]:
        if st.session_state[K.curQues] == 1:
            preButton = qcol3.button("上题", icon=":material/arrow_back_ios:", disabled=True)
        else:
            preButton = qcol3.button("上题", icon=":material/arrow_back_ios:", on_click=changeCurQues, args=(-1, quesCount,))
        if st.session_state[K.curQues] == quesCount:
            nextButton = qcol4.button("下题", icon=":material/arrow_forward_ios:", disabled=True)
        else:
            nextButton = qcol4.button("下题", icon=":material/arrow_forward_ios:", on_click=changeCurQues, args=(1, quesCount,))
        submitButton = qcol1.button("交卷", icon=":material/publish:")
    elif st.session_state[K.confirmSubmit]:
        preButton = qcol3.button("上题", icon=":material/arrow_back_ios:", disabled=True)
        nextButton = qcol4.button("下题", icon=":material/arrow_forward_ios:", disabled=True)
        submitButton = qcol1.button("交卷", icon=":material/publish:", disabled=True)
    elif st.session_state[K.curQues] == 0:
        preButton = qcol3.button("上题", icon=":material/arrow_back_ios:", disabled=True)
        nextButton = qcol4.button("下题", icon=":material/arrow_forward_ios:", on_click=changeCurQues, args=(1, quesCount,))
        submitButton = qcol1.button("交卷", icon=":material/publish:", disabled=True)
    elif st.session_state[K.curQues] == 1:
        preButton = qcol3.button("上题", icon=":material/arrow_back_ios:", disabled=True)
        nextButton = qcol4.button("下题", icon=":material/arrow_forward_ios:", on_click=changeCurQues, args=(1, quesCount,))
        submitButton = qcol1.button("交卷", icon=":material/publish:", disabled=True)
    elif st.session_state[K.curQues] == quesCount:
        preButton = qcol3.button("上题", icon=":material/arrow_back_ios:", on_click=changeCurQues, args=(-1, quesCount,))
        nextButton = qcol4.button("下题", icon=":material/arrow_forward_ios:", disabled=True)
        submitButton = qcol1.button("交卷", icon=":material/publish:")
        st.session_state[K.flagCompleted] = True
    elif 1 < st.session_state[K.curQues] < quesCount:
        preButton = qcol3.button("上题", icon=":material/arrow_back_ios:", on_click=changeCurQues, args=(-1, quesCount,))
        nextButton = qcol4.button("下题", icon=":material/arrow_forward_ios:", on_click=changeCurQues, args=(1, quesCount,))
        submitButton = qcol1.button("交卷", icon=":material/publish:", disabled=True)
    # 答题卡: 按题号固定排序, 作答后不再整表重排; 同样就地渲染, 不再回填占位
    iCol1, iCol2 = st.columns(2)
    # 跳转目标一旦作答, 立即清空下拉选中, 避免显示"未作答"这类过期状态
    chosenCard = st.session_state.get(K.chosenID)
    if chosenCard not in cardIDs or chosenCard in doneIDs:
        st.session_state[K.chosenID] = None
    if cpCount == quesCount:
        iCol1.caption(":orange[作答提示: 全部题目已作答]")
    elif quesCount - cpCount > 40:
        iCol1.caption(f":blue[作答提示:] :red[你还有{quesCount - cpCount}道题未作答, 请尽快完成]")
    elif quesCount - cpCount > 0:
        unansweredText = "、".join(unansweredIDs)
        iCol1.caption(f":blue[作答提示:] :red[还有{quesCount - cpCount}题未作答(第{unansweredText}题), 可以在👉右侧下拉列表中跳转]")
    else:
        iCol1.caption(":red[你还未开始答题]")
    iCol2.selectbox(
        ":green[答题卡] :red[[题号顺序]]",
        options=cardIDs,
        index=None,
        placeholder="选择题目跳转",
        format_func=lambda cid: f"第{cid}题 [{typeMap.get(cid, '')}] {'已作答' if cid in doneIDs else '未作答'}",
        on_change=quesGoto,
        key="chosenID",
    )
    st.divider()
    if not st.session_state[K.confirmSubmit]:
        if st.session_state[K.curQues] == 0:
            currentRow = rows[0] if rows else None
        else:
            currentRow = next((each for each in rows if int(each[0]) == int(st.session_state[K.curQues])), None)
        if currentRow is not None:
            if st.session_state[K.goto]:
                st.session_state[K.goto] = False
                st.write("#### :blue[跳转到指定题号: ]")
            # 用内存答案覆盖库内答案, 保证作答后回显/统计立刻正确
            exam(rowWithAnswer(currentRow))
        if submitButton:
            # 交卷前先把内存答案落库, 主脚本打开的弹窗要读库
            flushPendingAnswer()
            # dialog 由主脚本打开: 在 fragment 内打开 dialog 可能导致弹窗不显示
            st.session_state[K.pendingSubmit] = True
            st.rerun(scope="app")
        preButton, nextButton, submitButton = False, False, False



@st.fragment
def addExamIDD():
    flagSuccess, examDateStr = False, ""
    # 创建一个空的itemArea
    itemArea = st.empty()
    with itemArea.container():
        # 获取考试名称输入
        examName = st.text_input("考试名称", value="", help="名称不能设置为练习题库(此为保留题库)")
        # 清理考试名称字符串
        examName = examName.replace("\n", "").replace("\t", "").strip()
        # 获取考试有效期输入
        examDate = st.date_input("请设置考试有效期", min_value=datetime.date.today() + datetime.timedelta(days=1), max_value=datetime.date.today() + datetime.timedelta(days=180), value=datetime.date.today() + datetime.timedelta(days=3), help="考试有效期最短1天, 最长180天, 默认3天")
        # 检查考试名称和有效期是否有效
        if examName and examDate and examName != "练习题库":
            # 创建添加考试场次的按钮
            buttonSubmit = st.button("添加考试场次")
            if buttonSubmit:
                # 将考试日期转换为字符串
                examDateStr = examDate
                # 将考试日期转换为时间戳
                examDate = int(time.mktime(time.strptime(f"{examDate} 23:59:59", "%Y-%m-%d %H:%M:%S")))
                # 查询数据库中是否已经存在该考试名称和站点
                sql = "SELECT ID from examidd where examName = %s and StationCN = %s"
                # 如果不存在，则插入新的考试场次
                if not execute_sql(cur, sql, (examName, st.session_state[K.StationCN])):
                    sql = "INSERT INTO examidd(examName, validDate, StationCN) VALUES(%s, %s, %s)"
                    execute_sql_and_commit(conn, cur, sql, (examName, examDate, st.session_state[K.StationCN]))
                    # 设置操作成功标志
                    flagSuccess = True
                    # 清空itemArea
                    itemArea.empty()
                else:
                    # 如果考试场次已存在，则显示错误信息
                    st.error(f"[{examName}] 考试场次已存在")
        else:
            # 如果考试名称为空，则显示警告信息
            if not examName:
                st.warning("请输入考试名称")
    # 如果操作成功，则进行后续处理
    if flagSuccess:
        # 查询数据库中是否成功添加了新的考试场次
        sql = f"SELECT ID from examidd where examName = '{examName}' and StationCN = '{st.session_state[K.StationCN]}'"
        if execute_sql(cur, sql):
            # 显示成功信息
            st.success(f"考试场次: [{examName}] 有效期: [{examDateStr} 23:59:59] 添加成功")
            # 更新关键操作日志
            updateKeyAction(f"新建考试场次{examName}")
            # 清空itemArea
            itemArea.empty()
        else:
            # 如果添加失败，则显示错误信息
            st.error(f"考试场次 [{examName}] 添加失败")


@st.fragment
def addStation():
    flagSuccess = False
    # 创建一个空的区域用于放置界面元素
    itemArea = st.empty()
    provinceOptions = [r[0] for r in execute_sql(cur,
        "SELECT DISTINCT Adm1_Name_ZH FROM hf_cn_city WHERE ISO_3166_1 = 'CN' AND Adm1_Name_ZH IS NOT NULL ORDER BY Adm1_Name_ZH")]
    with itemArea.container():
        # 输入站室名称
        sn = st.text_input("站室名称", value="")
        # 清除输入字符串中的多余空格
        sn = sn.replace("\n", "").replace("\t", "").strip()
        stationTable = f"setup_{normalize_identifier_part(sn)}"
        quotedStationTable = quote_identifier(stationTable)
        province = st.selectbox("所在省/直辖市", provinceOptions, index=None, placeholder="请选择")
        locationMap = {}
        if province:
            locations = execute_sql(cur, """
                SELECT Location_ID, Location_Name_ZH, AD_code
                FROM hf_cn_city
                WHERE ISO_3166_1 = 'CN' AND Adm1_Name_ZH = %s
                ORDER BY Location_ID
            """, (province,))
            locationMap = {f"{r[1]}（{r[2]}）": r[0] for r in locations}
        locationLabel = st.selectbox("所在城市/区县", list(locationMap), index=None, placeholder="请先选择省份") if province and locationMap else None
        if sn:
            # 添加按钮
            buttonSubmit = st.button("添加站室名称")
            if buttonSubmit and not locationLabel:
                st.warning("请选择所在城市/区县，用于天气和地图定位")
            elif buttonSubmit:
                # 查询站室名称是否已存在
                sql = "SELECT ID from stations where Station = %s"
                if not execute_sql(cur, sql, (sn,)):
                    sql = "INSERT INTO stations(Station, location_id) VALUES(%s, %s)"
                    execute_sql_and_commit(conn, cur, sql, (sn, locationMap[locationLabel]))
                    flagSuccess = True
                    # 清空区域
                    itemArea.empty()
                else:
                    # 如果站室名称已存在，显示错误信息
                    st.error(f"[{sn}] 已存在")
        else:
            # 如果站室名称为空，显示警告信息
            if not sn:
                st.warning("请输入站室名称")

    if flagSuccess:
        # 查询新添加的站室记录
        sql = "SELECT ID from stations where Station = %s"
        if execute_sql(cur, sql, (sn,)):
            # 查询是否存在以站室名称命名的临时表
            sql = ("SELECT TABLE_NAME FROM information_schema.TABLES "
                   "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = %s")
            tempTable = execute_sql(cur, sql, (stationTable,))
            if not tempTable:
                # 如果不存在，则创建临时表
                sql = f"""CREATE TABLE {quotedStationTable} (
                            ID INT NOT NULL AUTO_INCREMENT PRIMARY KEY,
                            paramName text not null,
                            param integer,
                            paramType text not null
                        );"""
                cur.execute(sql)
                conn.commit()
                # 将默认表的数据插入到新创建的临时表中
                sql = f"INSERT INTO {quotedStationTable}(paramName, param, paramType) SELECT paramName, param, paramType from setup_默认"
                execute_sql_and_commit(conn, cur, sql)

            # 遍历每个章节名称，并检查是否存在对应的章节记录
            for each in ["公共题库", "错题集", "关注题集"]:
                sql = "SELECT ID from questionaff where chapterName = %s and StationCN = %s"
                if not execute_sql(cur, sql, (each, sn)):
                    # 如果不存在，则插入新的章节记录
                    sql = "INSERT INTO questionaff(chapterName, StationCN, chapterRatio, examChapterRatio) VALUES(%s, %s, 10, 10)"
                    execute_sql_and_commit(conn, cur, sql, (each, sn))

            # 显示添加成功的消息
            st.success(f"[{sn}] 站室添加成功")
            # 更新关键操作记录
            updateKeyAction(f"新建站室{sn}")
            # 清空区域
            itemArea.empty()
        else:
            # 如果添加站室失败，显示错误信息
            st.error(f"[{sn}] 添加站室失败")


@st.fragment
def addUser():
    flagSuccess = False
    # 获取所有站室的中文名称
    stationCName = getStationCNALL()
    # 创建一个空的容器用于放置元素
    itemArea = st.empty()
    with itemArea.container():
        # 创建两列布局
        col1, col2 = st.columns(2)
        # 在第一列中创建一个数字输入框，用于输入用户编码
        userName = col1.number_input("用户编码", min_value=1, max_value=999999, value=1, help="建议使用员工编码, 姓名和站室可以有重复, 但是编码必须具有唯一性")
        # 在第二列中创建一个文本输入框，用于输入用户姓名
        userCName = col2.text_input("用户姓名", max_chars=10, autocomplete="name", help="请输入用户中文姓名")
        # 创建一个下拉选择器，用于选择站室
        defaultIndex = stationCName.index(st.session_state[K.StationCN]) if st.session_state[K.StationCN] in stationCName else 0
        station = st.selectbox("站室", stationCName, index=defaultIndex)
        # 创建一个密码输入框，用于输入密码
        userPassword1 = st.text_input("设置密码", max_chars=8, type="password", autocomplete="off", help="设置用户密码")
        # 再次创建一个密码输入框，用于确认密码
        userPassword2 = st.text_input("请再次输入密码", max_chars=8, type="password", placeholder="请与上一步输入的密码一致", autocomplete="off")
        # 创建一个开关，用于选择用户类型（管理员/普通用户）
        userType = st.toggle("管理员", value=False)
        # 清除用户姓名中的多余空格
        userCName = userCName.replace("\n", "").replace("\t", "").strip()
        # 检查所有必填项是否都已填写
        if userName and userCName and userPassword1 and userPassword2 and userPassword1 != "" and userPassword2 != "":
            # 创建一个提交按钮
            buttonSubmit = st.button("添加用户")
            if buttonSubmit:
                # 检查两次输入的密码是否一致
                if userPassword1 == userPassword2:
                    # 将用户编码转换为整数
                    un = int(userName)
                    # 根据用户类型设置用户类型字符串
                    if userType:
                        ut = "admin"
                    else:
                        ut = "user"
                    # 输出选择的站室
                    st.write(station)
                    # 检查用户是否已存在
                    sql = "SELECT ID from users where userName = %s"
                    if not execute_sql(cur, sql, (un,)):
                        # 加密密码
                        userPassword1 = getUserEDKeys(userPassword1, "enc")
                        # 插入新用户数据
                        sql = "INSERT INTO users(userName, userCName, userType, StationCN, userPassword) VALUES(%s, %s, %s, %s, %s)"
                        execute_sql_and_commit(conn, cur, sql, (un, userCName, ut, station, userPassword1))
                        # 设置操作成功标志
                        flagSuccess = True
                        # 清空容器
                        itemArea.empty()
                    else:
                        # 输出错误信息
                        st.error(f"ID: [{userName}] 姓名: [{userCName}] 用户已存在或用户编码重复")
                else:
                    # 输出密码不一致的错误信息
                    st.error("两次输入密码不一致")
        else:
            # 检查哪些必填项未填写，并输出相应的警告信息
            if not userCName:
                st.warning("请输入用户姓名")
            elif not userPassword1:
                st.warning("请输入密码")
            elif not userPassword2:
                st.warning("请确认密码")

    # 如果操作成功，则更新用户信息
    if flagSuccess:
        # 查询新用户数据
        sql = "SELECT ID from users where userName = " + str(un) + " and StationCN = '" + station + "' and userCName = '" + userCName + "'"
        if execute_sql(cur, sql):
            # 输出操作成功的提示信息
            st.success(f"ID: [{userName}] 姓名: [{userCName}] 类型: [{ut}] 站室: [{station}] 用户添加成功")
            # 记录操作日志
            updateKeyAction(f"新建用户: {userName} 姓名: {userCName} 类型: {ut} 站室: {station}")
            # 清空容器
            itemArea.empty()
        else:
            # 输出操作失败的错误信息
            st.error(f"ID: [{userName}] 姓名: [{userCName}] 类型: [{ut}] 站室: [{station}] 用户添加失败")


def updateDAParam(updateParamType):
    for key in st.session_state.keys():
        if key.startswith("dasetup_"):
            upID = key[key.find("_") + 1:]
            sql = f"UPDATE setup_{st.session_state[K.StationCN]} SET param = {int(st.session_state[key])} WHERE ID = {upID}"
            execute_sql_and_commit(conn, cur, sql)
    st.success(f"{updateParamType} 参数更新成功")
    updateKeyAction("考试参数更新")


def updateSwitchOption(quesType):
    if st.session_state[quesType]:
        sql = f"UPDATE setup_{st.session_state[K.StationCN]} set param = 1 where paramName = '{quesType}'"
    else:
        sql = f"UPDATE setup_{st.session_state[K.StationCN]} set param = 0 where paramName = '{quesType}'"
    execute_sql_and_commit(conn, cur, sql)
    if quesType == "测试模式":
        st.session_state[K.debug] = bool(st.session_state[quesType])
    if quesType == "时钟样式":
        st.session_state[K.clockType] = bool(st.session_state[quesType])
    #st.success(f"{quesType} 设置更新成功")


def setupReset():
    execute_sql_and_commit(conn, cur, sql=f"DELETE from setup_{st.session_state[K.StationCN]} where ID > 0")
    sql = f"INSERT INTO setup_{st.session_state[K.StationCN]}(paramName, param, paramType) SELECT paramName, param, paramType from setup_默认"
    execute_sql_and_commit(conn, cur, sql)
    sql = f"UPDATE questionaff set chapterRatio = 10, examChapterRatio = 10 where StationCN = '{st.session_state[K.StationCN]}' and (chapterName = '公共题库' or chapterName = '错题集')"
    execute_sql_and_commit(conn, cur, sql)
    sql = f"UPDATE questionaff set chapterRatio = 5, examChapterRatio = 5 where StationCN = '{st.session_state[K.StationCN]}' and chapterName <> '公共题库' and chapterName <> '错题集'"
    execute_sql_and_commit(conn, cur, sql)
    st.success("所有设置已重置")
    updateKeyAction("重置所有设置")


def updateAIModel():
    sql = f"UPDATE setup_{st.session_state[K.StationCN]} set param = 0 where paramType = 'others' and paramName like '%大模型'"
    execute_sql_and_commit(conn, cur, sql)
    sql = f"UPDATE setup_{st.session_state[K.StationCN]} set param = 1 where paramType = 'others' and paramName = '{st.session_state[K.AIModel]}'"
    execute_sql_and_commit(conn, cur, sql)
    st.success(f"LLM大模型已设置为{st.session_state[K.AIModel]}")


@st.fragment
def updateAIModel2(AIOption, AIOptionIndex):
    sql = f"UPDATE setup_{st.session_state[K.StationCN]} set param = 0 where paramType = 'others' and paramName like '%大模型'"
    execute_sql_and_commit(conn, cur, sql)
    sql = f"UPDATE setup_{st.session_state[K.StationCN]} set param = 1 where paramType = 'others' and paramName = '{AIOption[AIOptionIndex]}'"
    execute_sql_and_commit(conn, cur, sql)
    # 默认模型已变, 让大模型列表缓存失效
    st.session_state.pop(K.aiOptionCache, None)


def ensureAIModelSubParams():
    # 每个会话只需确认一次, 否则每次作答渲染都要多跑两条 SELECT
    if st.session_state.get(K.aiSubParamsReady):
        return
    tableName = quote_identifier(f"setup_{st.session_state[K.StationCN]}")
    for paramName in ("千问解析模式", "DeepSeek解析模式"):
        if not execute_sql(cur, f"SELECT ID FROM {tableName} WHERE paramName = %s", (paramName,)):
            execute_sql_and_commit(
                conn, cur,
                f"INSERT INTO {tableName}(paramName, param, paramType) VALUES(%s, %s, %s)",
                (paramName, 0, "others"),
            )
    st.session_state[K.aiSubParamsReady] = True


def updateAIModelSetting(providerParamName, subParamName="", subParamValue=0):
    tableName = quote_identifier(f"setup_{st.session_state[K.StationCN]}")
    execute_sql_and_commit(
        conn, cur,
        f"UPDATE {tableName} SET param = 0 WHERE paramType = 'others' AND paramName LIKE '%大模型'",
    )
    execute_sql_and_commit(
        conn, cur,
        f"UPDATE {tableName} SET param = 1 WHERE paramName = %s",
        (providerParamName,),
    )
    if subParamName:
        execute_sql_and_commit(
            conn, cur,
            f"UPDATE {tableName} SET param = %s WHERE paramName = %s",
            (int(subParamValue), subParamName),
        )
    # 模型/解析模式已变更, 让会话里的参数缓存与大模型列表缓存失效
    st.session_state.pop(K.aiOptionCache, None)
    st.session_state.pop(K.paramCache, None)


def highlight_max(x, forecolor='black', backcolor='yellow'):
    is_max = x == x.max()

    return [f'color: {forecolor}; background-color: {backcolor}' if v else '' for v in is_max]


def queryExamAnswer(tablename):
    if tablename == "morepractise":
        chosenType = ["错题"]
    else:
        chosenType = ["对题", "错题"]
    options = st.multiselect(
        "查询类型",
        chosenType,
        ["错题"],
    )
    if options:
        searchButton = st.button("查询")
        if searchButton:
            if len(options) == 2:
                sql = "SELECT Question, qOption, qAnswer, qType, qAnalysis, userAnswer, ID from " + tablename + " where userAnswer <> '' and userName = " + str(st.session_state[K.userName]) + " order by ID"
            elif len(options) == 1:
                if options[0] == "对题":
                    sql = "SELECT Question, qOption, qAnswer, qType, qAnalysis, userAnswer, ID from " + tablename + " where userAnswer <> '' and qAnswer = userAnswer and userName = " + str(st.session_state[K.userName]) + " order by ID"
                elif options[0] == "错题":
                    sql = "SELECT Question, qOption, qAnswer, qType, qAnalysis, userAnswer, ID from " + tablename + " where userAnswer <> '' and qAnswer <> userAnswer and userName = " + str(st.session_state[K.userName]) + " order by ID"
                else:
                    sql = ""
            else:
                sql = ""
            rows = execute_sql(cur, sql)
            if rows:
                for row in rows:
                    if row[2] != row[5]:
                        flagAnswer = "错误"
                        st.subheader("", divider="red")
                    else:
                        flagAnswer = "正确"
                        st.subheader("", divider="green")
                    st.subheader(f"题目: :grey[{row[0]}]")
                    if row[3] == "单选题":
                        st.write(":red[标准答案:]")
                        option, userAnswer = [], ["A", "B", "C", "D"]
                        tmp = row[1].replace("；", ";").split(";")
                        for index, each in enumerate(tmp):
                            each = each.replace("\n", "").replace("\t", "").strip()
                            option.append(f"{userAnswer[index]}. {each}")
                        st.radio(" ", option, key=f"compare_{row[6]}", index=int(row[2]), horizontal=True, label_visibility="collapsed", disabled=True)
                        st.write(f"你的答案: :red[{userAnswer[int(row[5])]}] 你的选择为: :blue[[{flagAnswer}]]")
                    elif row[3] == "多选题":
                        userOption = ["A", "B", "C", "D", "E", "F", "G", "H"]
                        st.write(":red[标准答案:]")
                        option = row[1].replace("；", ";").split(";")
                        orgOption = row[2].replace("；", ";").split(";")
                        for index, value in enumerate(option):
                            value = value.replace("\n", "").replace("\t", "").strip()
                            if str(index) in orgOption:
                                st.checkbox(f"{userOption[index]}. {value}:", value=True, disabled=True)
                            else:
                                st.checkbox(f"{userOption[index]}. {value}:", value=False, disabled=True)
                        userAnswer = row[5].replace("；", ";").split(";")
                        tmp = ""
                        for each in userAnswer:
                            tmp = tmp + userOption[int(each)] + ", "
                        st.write(f"你的答案: :red[{tmp[:-2]}] 你的选择为: :blue[[{flagAnswer}]]")
                    elif row[3] == "判断题":
                        st.write(":red[标准答案:]")
                        option = ["A. 正确", "B. 错误"]
                        tmp = int(row[2]) ^ 1
                        st.radio(" ", option, key=f"compare_{row[6]}", index=tmp, horizontal=True, label_visibility="collapsed", disabled=True)
                        tmp = int(row[5]) ^ 1
                        st.write(f"你的答案: :red[{option[tmp]}] 你的选择为: :blue[[{flagAnswer}]]")
                    elif row[3] == "填空题":
                        option = row[2].replace("；", ";").split(";")
                        userAnswer = row[5].replace("；", ";").split(";")
                        st.write(":red[标准答案:]")
                        for index, value in enumerate(option):
                            st.write(f"第{index + 1}个填空: :green[{value}]")
                        st.write("你的答案:")
                        for index, value in enumerate(userAnswer):
                            st.write(f"第{index + 1}个填空: :red[{value}]")
                        st.write(f"你的填写为: :blue[[{flagAnswer}]]")
                    if row[4] != "":
                        st.markdown(f"答案解析: :green[{row[4]}]")
            else:
                st.info("暂无数据")
    else:
        st.warning("请设置查询类型")


def queryExamResult():
    # 初始化查询选项列表
    searchOption = []

    # 构建SQL查询语句
    sql = f"SELECT ID, examName from examidd where StationCN = '{st.session_state[K.StationCN]}' order by ID"
    # 执行SQL查询
    rows = execute_sql(cur, sql)

    # 遍历查询结果，将考试名称添加到查询选项列表中
    for row in rows:
        searchOption.append(row[1])

    # 创建下拉选择框，供用户选择考试场次
    searchExamName = st.selectbox("请选择考试场次", searchOption, index=None)

    # 创建多选框，供用户选择查询类型
    options = st.multiselect(
        "查询类型",
        ["通过", "未通过"],
        ["未通过"],
    )

    # 根据用户是否选择了考试场次，设置查询按钮的可用状态
    if searchExamName:
        searchButton = st.button("查询")
    else:
        searchButton = st.button("查询", disabled=True)

    # 当用户点击查询按钮且选择了考试场次时，执行查询逻辑
    if searchButton and searchExamName:
        if options:
            # 创建标签页
            tab1, tab2 = st.tabs(["简报", "详情"])

            # 构建SQL查询语句
            sql = f"SELECT userName, userCName, examScore, examDate, examPass from examresult where examName = '{searchExamName}' and ("
            for each in options:
                if each == "通过":
                    sql = sql + " examPass = 1 or "
                elif each == "未通过":
                    sql = sql + " examPass = 0 or "
            if sql.endswith(" or "):
                sql = sql[:-4] + ") order by ID DESC"

            # 执行SQL查询
            rows = execute_sql(cur, sql)

            # 处理查询结果
            if rows:
                df = pd.DataFrame(rows, dtype=str)
                df.columns = ["编号", "姓名", "成绩", "考试日期", "考试结果"]
                for index, value in enumerate(rows):
                    df.loc[index, "考试日期"] = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(int(df["考试日期"][index])))
                    df.loc[index, "考试结果"] = "通过" if int(df["考试结果"][index]) == 1 else "未通过"

                # 在详情标签页中显示查询结果
                tab2.dataframe(df.style.apply(highlight_max, backcolor='yellow', subset=["成绩", "考试结果"]))

            # 在简报标签页中显示查询结果的摘要信息
            if rows:
                for row in rows:
                    tab1.markdown(f"考生ID:  :red[{row[0]}] 考生姓名: :red[{row[1]}] 考试时间: :red[{time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(row[3]))}]")
                    tab1.subheader(f"考试成绩: {row[2]} 分")
                    if row[4] == 1:
                        tab1.subheader("考试结果: :blue[通过] 👏")
                        tab1.subheader("", divider="orange")
                    else:
                        tab1.subheader("考试结果: :red[未通过] 😝")
                        tab1.subheader("", divider="red")
            else:
                st.info("暂无数据")
        else:
            st.warning("请设置查询类型")


def queryExamResultUsers():
    # 初始化一个空列表，用于存储考试名称
    ExamNamePack = []

    # 构建SQL查询语句，获取指定站室的考试名称
    sql = f"SELECT ID, examName from examidd where StationCN = '{st.session_state[K.StationCN]}' order by ID"
    # 执行SQL查询，获取考试名称
    rows = execute_sql(cur, sql)

    # 遍历查询结果，将考试名称添加到ExamNamePack列表中
    for row in rows:
        ExamNamePack.append(row[1])

    # 使用streamlit的selectbox组件，让用户选择考试场次
    searchExamName = st.selectbox("请选择考试场次", ExamNamePack, index=None)

    # 使用streamlit的multiselect组件，让用户选择查询类型
    options = st.multiselect(
        "查询类型",
        ["已参加考试", "未参加考试"],
        ["未参加考试"],
    )

    # 使用streamlit的button组件，让用户点击查询按钮
    searchButton = st.button("查询")

    # 如果用户点击了查询按钮并选择了考试场次
    if searchButton and searchExamName:
        if options:
            # 使用streamlit的tabs组件，创建两个标签页
            tab1, tab2 = st.tabs(["简报", "详情"])

            # 根据用户选择的查询类型构建不同的SQL查询语句
            if len(options) == 2:
                sql = "SELECT userName, userCName, StationCN from users where StationCN = '" + st.session_state[K.StationCN] + "' and userType <> 'supervisor' order by ID"
            elif len(options) == 1:
                if options[0] == "已参加考试":
                    sql = "SELECT users.userName, users.userCName, users.StationCN from users, examresult where users.userType <> 'supervisor' and examresult.examName = '" + searchExamName + "' and examresult.userName = users.userName and users.StationCN = '" + st.session_state[K.StationCN] + "'"
                elif options[0] == "未参加考试":
                    sql = "SELECT userName, userCName, StationCN from users where userType <> 'supervisor' and userName not in (SELECT users.userName from users, examresult where examresult.examName = '" + searchExamName + "' and examresult.userName = users.userName) and StationCN = '" + st.session_state[K.StationCN] + "'"

            # 执行SQL查询，获取用户信息
            rows = execute_sql(cur, sql)

            # 如果查询结果不为空
            if rows:
                # 将查询结果转换为DataFrame，并设置列名
                df = pd.DataFrame(rows)
                df.columns = ["编号", "姓名", "站室"]
                # 在第二个标签页中显示查询结果
                tab2.dataframe(df)

            # 再次遍历查询结果，获取每个考生的详细信息
            if rows:
                for row in rows:
                    # 构建SQL查询语句，获取每个考生的考试成绩
                    sql = "SELECT userName, userCName, examScore, examDate, examPass from examresult where examName = '" + searchExamName + "' and userName = " + str(row[0])
                    rows2 = execute_sql(cur, sql)

                    # 如果查询到考试成绩
                    if rows2:
                        # 在第一个标签页中显示考生的考试成绩和考试结果
                        tab1.markdown(f"考生ID:  :red[{rows2[0][0]}] 考生姓名: :red[{rows2[0][1]}] 考试时间: :red[{time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(rows2[0][3]))}]")
                        tab1.subheader(f"考试成绩: {rows2[0][2]} 分")
                        if rows2[0][4] == 1:
                            tab1.subheader("考试结果: :blue[通过] 👏")
                            tab1.subheader("", divider="orange")
                        else:
                            tab1.subheader("考试结果: :red[未通过] 🤪")
                            tab1.subheader("", divider="red")
                    else:
                        # 如果未查询到考试成绩，显示未参加考试的信息
                        tab1.subheader("未参加考试", divider="red")
                        tab1.markdown(f"考生ID:  :red[{row[0]}] 考生姓名: :red[{row[1]}] 站室: :red[{row[2]}]")
            else:
                # 如果没有查询到任何数据，显示提示信息
                st.info("暂无数据")
        else:
            # 如果用户未选择任何查询类型，显示警告信息
            st.warning("请设置查询类型")


def verifyUserPW(vUserName, vUserPW):
    st.session_state[K.userPwRecheck] = False
    vUserEncPW = ""
    sql = f"SELECT userPassword from users where userName = {vUserName}"
    pwTable = execute_sql(cur, sql)
    if pwTable:
        vUserEncPW = pwTable[0][0]
        vUserDecPW = getUserEDKeys(vUserEncPW, "dec")
        if vUserPW == vUserDecPW:
            st.session_state[K.userPwRecheck] = True

    return st.session_state[K.userPwRecheck], vUserEncPW


def resetPassword():
    # 显示副标题和分隔线
    st.subheader(":orange[密码重置及更改账户类型]", divider="red")

    # 检查是否需要重置用户信息
    if st.session_state[K.userPwRecheck]:
        # 显示重置用户信息提示
        st.write(":red[**重置用户信息**]")

        rCol1, rCol2 = st.columns(2)

        userID, userCName = [], []
        sql = """SELECT userName, userCName, StationCN from users
                 ORDER BY StationCN COLLATE utf8mb4_zh_0900_as_cs,
                          userCName COLLATE utf8mb4_zh_0900_as_cs, ID"""
        rows = execute_sql(cur, sql)
        for row in rows:
            userID.append(row[0])
            userCName.append(f'{row[1]} - {row[2]}')
        query_userCName = rCol1.selectbox("请选择用户", userCName, index=None)
        if query_userCName is not None:
            rUserName = userID[userCName.index(query_userCName)]

        if query_userCName:

            with rCol2:
                rUserType = False

                # 根据用户类型设置开关
                if rows[0][1] == "admin" or rows[0][1] == "supervisor":
                    rUserType = st.toggle("管理员", value=True)
                elif rows[0][1] == "user":
                    rUserType = st.toggle("管理员", value=False)

                # 显示重置类型提示
                st.write("重置类型")

                # 创建重置类型的复选框
                rOption1 = st.checkbox("密码", value=False)
                rOption2 = st.checkbox("账户类型", value=False)

            # 创建重置按钮
            btnResetUserPW = st.button("重置", type="primary")

            # 检查是否点击了重置按钮并选择了重置类型
            if btnResetUserPW and (rOption1 or rOption2):
                st.button("确认重置", type="secondary", on_click=actionResetUserPW, args=(rUserName, rOption1, rOption2, rUserType,))
                st.session_state[K.userPwRecheck] = False
            # 如果未选择任何重置类型，显示警告
            elif not rOption1 and not rOption2:
                st.warning("请选择重置类型")
    # 如果不需要重置用户信息，显示密码输入框
    else:
        vUserPW = st.text_input("请输入密码", max_chars=8, placeholder="请输入管理员密码, 以验证身份", type="password", autocomplete="off")

        # 检查是否输入了密码
        if vUserPW:
            # 验证密码
            if verifyUserPW(st.session_state[K.userName], vUserPW)[0]:
                st.rerun()
            # 如果密码错误，显示错误提示
            else:
                st.error("密码错误, 请重新输入")


def actionResetUserPW(rUserName, rOption1, rOption2, rUserType):
    rInfo = ""

    # 如果 rOption1 为真
    if rOption1:
        # 获取用户加密密钥
        resetPW = getUserEDKeys("1234", "enc")
        # 构建 SQL 更新语句
        sql = f"UPDATE users SET userPassword = '{resetPW}' where userName = {rUserName}"
        # 执行 SQL 并提交
        execute_sql_and_commit(conn, cur, sql)
        # 更新信息，表示密码已重置
        rInfo += "密码已重置为: 1234 / "
        # 更新操作日志
        updateKeyAction("密码重置")

    # 如果 rOption2 为真
    if rOption2:
        # 如果 rUserType 有值
        if rUserType:
            # 构建 SQL 更新语句，将用户类型更改为管理员
            sql = f"UPDATE users SET userType = 'admin' where userName = {rUserName}"
            # 更新信息，表示账户类型已更改为管理员
            rInfo += "账户类型已更改为: 管理员 / "
            # 更新操作日志
            updateKeyAction("更改账户类型为管理员")
        else:
            # 构建 SQL 更新语句，将用户类型更改为普通用户
            sql = f"UPDATE users SET userType = 'user' where userName = {rUserName}"
            # 更新信息，表示账户类型已更改为用户
            rInfo += "账户类型已更改为: 用户 / "
            # 更新操作日志
            updateKeyAction("更改账户类型为用户")
        # 执行 SQL 并提交
        execute_sql_and_commit(conn, cur, sql)

    # 显示操作结果
    st.success(f"**{rInfo[:-3]}**")


def displayKeyAction():
    # 显示标题和操作日志分隔线
    st.subheader(":violet[操作日志]", divider="red")

    # 检查会话状态中的用户密码是否已重新检查
    if st.session_state[K.userPwRecheck]:
        # 构造SQL查询语句，从keyactionlog表中查询操作日志
        sql = "SELECT userName, userCName, StationCN, userAction, FROM_UNIXTIME(actionDate) from keyactionlog order by actionDate DESC"
        # 执行SQL查询
        rows = execute_sql(cur, sql)
        # 如果查询结果不为空
        if rows:
            # 将查询结果转换为DataFrame，并设置列名
            df = pd.DataFrame(rows, columns=["用户编码", "用户姓名", "所属站室", "操作内容", "操作时间"])
            # 显示DataFrame
            st.write(df)
    else:
        # 提示用户输入密码
        vUserPW = st.text_input("请输入密码", max_chars=8, placeholder="请输入管理员密码, 以验证身份", type="password", autocomplete="off")
        # 如果用户输入密码
        if vUserPW:
            # 验证用户密码
            if verifyUserPW(st.session_state[K.userName], vUserPW)[0]:
                # 密码验证成功，重新运行函数
                st.rerun()
            else:
                # 密码验证失败，显示错误信息
                st.error("密码错误, 请重新输入")


def getAllStations():
    STATIONPACK, stationIndex = [], 0
    sql = "SELECT Station from stations where Station <> '调控中心' order by ID"
    rows = execute_sql(cur, sql)
    for row in rows:
        STATIONPACK.append(row[0])
        if st.session_state[K.StationCN] == row[0]:
            stationIndex = rows.index(row)

    return STATIONPACK, stationIndex


def demo1():
    st.subheader(":orange[A.I. 填空题答案判断]", divider="rainbow")
    st.caption("整体语义判断, 而非逐字比较。A.I. 返回结构化 JSON, 页面以 Markdown 展示 (Demo)")
    AIModelName = st.radio("选择判断模型", ("通义千问", "Kimi", "DeepSeek"), horizontal=False, key="demo1_model")
    text1 = st.text_area("挖空题干(空格用 () 表示)", value="发送清管器时，手动开启电动阀()，开度在10%左右，向发球筒内充油。当发球筒内充满油以后，打开发球筒上端()进行放气，注意控制开度，使其缓慢充油。开启电动阀3209、3211，关闭电动阀()，使清管器发送出站。")
    text2 = st.text_area("标准答案(多空用 ; 分隔)", value="3209;排气阀;3210")
    text3 = st.text_area("用户填空(多空用 ; 分隔)", placeholder="例如：3209;排气阀;3210")
    buttonJudge = st.button("开始判断", type="primary")
    if buttonJudge:
        if text1 == "" or text2 == "" or text3 == "":
            st.warning("请完整填写挖空题干、标准答案和用户填空")
        else:
            with st.spinner(f"正在使用 :red[{AIModelName}] 进行整体判断..."):
                result = fibJudgeJson_AI(text1, text2, text3, AIModelName)
            if not result:
                st.error("判断失败, 请检查对应模型的 API 密钥配置或稍后重试")
            elif result.get("_error"):
                st.error(result.get("_error"))
            elif result.get("reportMarkdown"):
                st.markdown(result.get("reportMarkdown"))
            else:
                st.error("判断结果格式异常, 请稍后重试")


def demo2():
    st.subheader(":orange[A.I. 简答题答案判断]", divider="rainbow")
    st.caption("整体语义判断并核对关键点覆盖情况。A.I. 返回结构化 JSON, 页面以 Markdown 展示 (Demo)")
    AIModelName = st.radio("选择判断模型", ("通义千问", "Kimi", "DeepSeek"), horizontal=False, key="demo2_model")
    text1 = st.text_area("简答题题干", value="请简述发送清管器出站的操作流程。")
    text2 = st.text_area("参考答案(含关键要点)", value="1. 手动开启电动阀3209，开度约10%，向发球筒内充油。\n2. 发球筒充满油后，打开发球筒上端排气阀放气，注意控制开度，使其缓慢充油。\n3. 开启电动阀3209、3211，关闭电动阀3210，使清管器发送出站。")
    text3 = st.text_area("用户回答", placeholder="请输入你的回答，例如：先开电动阀3209充油，充满后打开排气阀放气，最后开启3209、3211并关闭3210发球。")
    buttonJudge = st.button("开始判断", type="primary")
    if buttonJudge:
        if text1 == "" or text2 == "" or text3 == "":
            st.warning("请完整填写题干、参考答案和用户回答")
        else:
            with st.spinner(f"正在使用 :red[{AIModelName}] 进行判断..."):
                result = shortAnswerJudgeJson_AI(text1, text2, text3, AIModelName)
            if not result:
                st.error("判断失败, 请检查对应模型的 API 密钥配置或稍后重试")
            elif result.get("_error"):
                st.error(result.get("_error"))
            elif result.get("reportMarkdown"):
                st.markdown(result.get("reportMarkdown"))
            else:
                st.error("判断结果格式异常, 请稍后重试")


def demo3_split_answer(value):
    text = "" if value is None else str(value)
    return [x.strip() for x in text.replace("；", ";").split(";") if x.strip()]


def demo3_is_correct(qType, qAnswer, userAnswer):
    if qType == "填空题":
        std = "" if qAnswer is None else str(qAnswer)
        user = "" if userAnswer is None else str(userAnswer)
        return std.replace(" ", "").lower() == user.replace(" ", "").lower()
    std, user = demo3_split_answer(qAnswer), demo3_split_answer(userAnswer)
    if not std or not user:
        return False
    if qType == "多选题":
        return sorted(set(std)) == sorted(set(user))
    return std == user


def demo3_format_answer(qType, qOption, answer):
    parts = demo3_split_answer(answer)
    if qType == "判断题":
        labels = ("正确", "错误")
        return "、".join(labels[int(p)] if p.isdigit() and int(p) < len(labels) else p for p in parts)
    if qType in ("单选题", "多选题", "选择题"):
        options = [o.strip() for o in str(qOption or "").replace("；", ";").split(";")]
        texts = []
        for p in parts:
            if p.isdigit() and 0 <= int(p) < len(options):
                idx = int(p)
                letter = chr(65 + idx) if idx < 26 else str(idx + 1)
                texts.append(f"{letter}. {options[idx]}")
            else:
                texts.append(p)
        return "、".join(texts)
    return "；".join(parts)


def demo3():
    st.subheader(":orange[A.I. 练习评测]", divider="rainbow")
    st.caption("数据来源: 练习评测样本; A.I. 返回结构化 JSON, 页面以 Markdown 展示强项与弱项 (Demo)")
    AIModelName = st.radio("选择评测模型", ("通义千问", "Kimi", "DeepSeek"), horizontal=False, key="demo3_model")
    st.markdown("**评测依据**: 题型、题干、选项、标准答案、用户答案、判题结果及已有解析。\n\n点击“开始评测”将整份练习卷和用户每题是否正确发送给 A.I.")
    if not st.button("开始评测", type="primary"):
        return

    sql = ("SELECT TABLE_NAME FROM information_schema.TABLES "
           "WHERE TABLE_SCHEMA = DATABASE() AND LOWER(TABLE_NAME) = LOWER(%s)")
    tables = execute_sql(cur, sql, ("练习评测样本",))
    if not tables:
        st.error("未找到数据表 练习评测样本, 请检查数据库")
        return
    tableName = tables[0][0]

    sql = (f"SELECT ID, Question, qOption, qAnswer, qType, qAnalysis, userAnswer "
           f"FROM `{tableName}` WHERE userAnswer IS NOT NULL AND userAnswer <> '' ORDER BY ID")
    rows = execute_sql(cur, sql)
    if not rows:
        st.warning("该表中暂无已作答的练习记录")
        return

    wrongLines, examLines = [], []
    rightCount = 0
    for row in rows:
        qid, question, qOption, qAnswer, qType, qAnalysis, userAnswer = row
        qType = "" if qType is None else str(qType).strip()
        correct = demo3_is_correct(qType, qAnswer, userAnswer)
        if correct:
            rightCount += 1
        stdText = demo3_format_answer(qType, qOption, qAnswer)
        userText = demo3_format_answer(qType, qOption, userAnswer)
        if qType in ("单选题", "多选题", "选择题"):
            optionText = " / ".join(
                f"{chr(65 + i)}. {o.strip()}"
                for i, o in enumerate(str(qOption or "").replace("；", ";").split(";"))
                if o.strip()
            )
        else:
            optionText = ""
        analysisText = "" if qAnalysis is None else str(qAnalysis).strip()[:1200]

        if not correct:
            wrongLines.append(
                f"【第{qid}题 | {qType}】\n"
                f"题目: {question}\n"
                + (f"选项: {optionText}\n" if optionText else "")
                + f"正确答案: {stdText}\n用户答案: {userText}\n"
                + (f"解析: {analysisText}\n" if analysisText else "")
            )
        examLines.append(
            f"【第{qid}题 | {qType}】\n"
            f"题目: {question}\n"
            + (f"选项: {optionText}\n" if optionText else "")
            + f"标准答案(qAnswer): {qAnswer} -> {stdText}\n"
            + f"用户答案(userAnswer): {userAnswer} -> {userText}\n"
            + f"系统判定: {'正确' if correct else '错误'}\n"
            + (f"解析: {analysisText}\n" if analysisText else "")
        )

    wrongCount = len(rows) - rightCount
    summary = (f"总题数: {len(rows)} | 正确: {rightCount} | 错误: {wrongCount} | "
               f"正确率: {rightCount / len(rows):.0%}")
    wrongText = summary + "\n\n" + ("\n".join(wrongLines) if wrongLines else "全部答对, 暂无错题。")
    examText = f"练习概览: {summary}\n\n" + "\n\n".join(examLines)

    #st.markdown("**错误题目 / 正确答案 / 用户答案**")
    st.title("错误题目 / 正确答案 / 用户答案")
    st.text_area("错误详情", value=wrongText, height=340, key="demo3_wrong_text", label_visibility="collapsed")

    with st.spinner(f"正在使用 :red[{AIModelName}] 评测整份练习卷..."):
        result = examEvaluateJson_AI(examText, AIModelName)
    if not result:
        st.error("评测失败, 请检查对应模型的 API 密钥配置或稍后重试")
        return
    if result.get("_error"):
        st.error(result.get("_error"))
        return
    if not result.get("reportMarkdown"):
        st.error("评测结果格式异常, 请稍后重试")
        return

    st.markdown("<style>"
                "div[data-testid='stMarkdownContainer'] h1,"
                "div[data-testid='stMarkdownContainer'] h2{font-size:1.2rem!important;line-height:1.6!important;margin:0.6rem 0 0.3rem!important}"
                "div[data-testid='stMarkdownContainer'] h3{font-size:1.1rem!important;margin:0.5rem 0 0.25rem!important}"
                "div[data-testid='stMarkdownContainer'] p,"
                "div[data-testid='stMarkdownContainer'] li{font-size:1.15rem!important;line-height:1.85!important}"
                "textarea{font-size:1.1rem!important;line-height:1.7!important}"
                "</style>", unsafe_allow_html=True)
    #st.markdown("**A.I. 评测报告**")
    st.title("A.I. 练习评测报告 :blue[cool] :sunglasses:")
    st.markdown(result.get("reportMarkdown"))


def project_qa_normalize(value):
    text = str(value or "").lower()
    text = re.sub(r"\s+", "", text)
    return re.sub(r"[，。？！、；：,.?!;:'“”‘’（）()《》<>【】\[\]{}]+", "", text)


def project_qa_bigrams(text):
    return {text[i:i + 2] for i in range(len(text) - 1)}


def project_qa_load():
    path = os.path.join(".", "Demo", "project_qa_kb.json")
    try:
        with open(path, "r", encoding="utf-8") as f:
            kb = json.load(f)
        return kb.get("items", []), kb.get("categories", [])
    except Exception:
        return [], []


def project_qa_match(question, items):
    q = project_qa_normalize(question)
    if not q:
        return None, 0

    qChars = set(q)
    qBigrams = project_qa_bigrams(q)
    bestItem, bestScore = None, 0

    for item in items:
        score = 0
        candidates = [item.get("question", "")] + [str(x) for x in item.get("aliases", [])]
        candidates = [project_qa_normalize(x) for x in candidates]
        candidates = [x for x in candidates if x]

        for cand in candidates:
            if q == cand:
                score = max(score, 120)
            elif len(cand) >= 4 and len(q) >= 4 and (q in cand or cand in q):
                score = max(score, 85)
            score += len(qChars & set(cand)) * 2
            score += len(qBigrams & project_qa_bigrams(cand)) * 3

        for keyword in item.get("keywords", []):
            keyword = project_qa_normalize(keyword)
            if keyword and keyword in q:
                score += 15

        if score > bestScore:
            bestItem, bestScore = item, score

    return bestItem, bestScore


def project_qa_answer(question, items):
    item, score = project_qa_match(question, items)
    if item is None or score < 20:
        answer = ("我暂时没有把这个问题整理进演示知识库。\n\n"
                  "可以从上方推荐问题中选择，或换个说法，例如“项目亮点”“技术栈”“智能练习”“安全机制”。")
        return answer, [], None

    sources = [str(x) for x in item.get("sources", []) if x]
    answer = str(item.get("answer", "")).strip()
    return answer, sources, item.get("question", "")


def demo4():
    st.subheader(":orange[项目知识库 Q&A]", divider="rainbow")
    st.caption("支持稳定问答和 Qwen RAG 在线问答两种模式；RAG 使用 text-embedding-v4 检索、qwen-max 生成。")
    st.markdown("""
    <style>
    div[data-testid="stChatMessage"] p,
    div[data-testid="stChatMessage"] li,
    div[data-testid="stChatMessage"] td,
    div[data-testid="stChatMessage"] th {
        font-size: 1.12rem !important;
        line-height: 1.8 !important;
    }
    div[data-testid="stChatMessage"] h1,
    div[data-testid="stChatMessage"] h2,
    div[data-testid="stChatMessage"] h3,
    div[data-testid="stChatMessage"] h4 {
        font-size: 1.18rem !important;
        line-height: 1.6 !important;
    }
    div[data-testid="stChatMessage"] div[data-testid="stCaptionContainer"] {
        font-size: 0.95rem !important;
        line-height: 1.6 !important;
    }
    </style>
    """, unsafe_allow_html=True)

    items, categories = project_qa_load()
    if not items:
        st.error("未找到 Demo/project_qa_kb.json，请检查知识库数据文件。")
        return

    if K.project_qa_mode not in st.session_state:
        st.session_state[K.project_qa_mode] = "稳定问答"
    if K.project_qa_messages not in st.session_state:
        st.session_state[K.project_qa_messages] = []
    if K.project_rag_messages not in st.session_state:
        st.session_state[K.project_rag_messages] = []

    def submit_project_qa(question):
        question = str(question or "").strip()
        if not question:
            return
        answer, sources, matched = project_qa_answer(question, items)
        st.session_state[K.project_qa_messages].append({"role": "user", "content": question})
        st.session_state[K.project_qa_messages].append({
            "role": "assistant",
            "content": answer,
            "sources": sources,
            "matched": matched,
        })
        st.rerun()

    def submit_project_rag(question):
        question = str(question or "").strip()
        if not question:
            return
        with st.spinner("正在检索项目资料并调用 Qwen 生成回答..."):
            result = project_rag.rag_answer(question)
        st.session_state[K.project_rag_messages].append({"role": "user", "content": question})
        st.session_state[K.project_rag_messages].append({
            "role": "assistant",
            "content": result.get("answer", ""),
            "references": result.get("references", []),
            "error": result.get("error", False),
        })
        st.rerun()

    mode = st.radio("演示模式", ("稳定问答", "Qwen RAG 问答"),
                    horizontal=True, key="project_qa_mode")

    if mode == "稳定问答":
        metricCols = st.columns(4)
        metricCols[0].metric("知识条目", len(items))
        metricCols[1].metric("知识分类", len(categories))
        metricCols[2].metric("覆盖来源", len({s for item in items for s in item.get("sources", [])}))
        metricCols[3].metric("演示模式", "离线可运行")
    else:
        status = project_rag.index_status()
        metricCols = st.columns(4)
        metricCols[0].metric("索引切片", status.get("chunks", 0))
        metricCols[1].metric("向量维度", status.get("dimension", 0))
        metricCols[2].metric("生成模型", project_rag.CHAT_MODEL)
        metricCols[3].metric("状态", "已建立" if status.get("exists") else "未建立")
        if not status.get("exists"):
            st.warning("尚未找到 RAG 索引，请重建知识索引后再提问。")
        if st.session_state.get(K.userType) == "admin":
            if st.button("重建知识索引", key="project_rag_rebuild"):
                try:
                    with st.spinner("正在读取文档并生成向量索引..."):
                        count = project_rag.build_index()
                    st.success(f"知识索引重建完成，共 {count} 条切片。")
                    st.rerun()
                except Exception as e:
                    st.error(f"索引重建失败：{type(e).__name__}: {str(e)[:200]}")
    style_metric_cards(border_left_color="#FF8C00")

    filterCol, clearCol = st.columns([5, 1])
    with filterCol:
        selectedCategory = st.radio("按主题筛选", ["全部"] + categories,
                                    horizontal=True, key="project_qa_category")
    with clearCol:
        if st.button("清空对话", key=f"project_qa_clear_{mode}"):
            if mode == "稳定问答":
                st.session_state[K.project_qa_messages] = []
            else:
                st.session_state[K.project_rag_messages] = []
            st.rerun()

    filteredItems = items if selectedCategory == "全部" else [
        item for item in items if item.get("category") == selectedCategory
    ]
    st.markdown("##### 推荐问题")
    quickCols = st.columns(3)
    for idx, item in enumerate(filteredItems[:6]):
        with quickCols[idx % 3]:
            question = item.get("question", "")
            key = f"project_qa_quick_{mode}_{item.get('id', idx)}"
            if st.button(question, key=key, use_container_width=True):
                if mode == "稳定问答":
                    submit_project_qa(question)
                else:
                    submit_project_rag(question)

    st.divider()
    messages = st.session_state[K.project_qa_messages] if mode == "稳定问答" else st.session_state[K.project_rag_messages]
    if not messages:
        with st.chat_message("assistant"):
            if mode == "稳定问答":
                st.markdown("您好，我是 E-Test 项目知识库助手。您可以问我项目定位、功能模块、技术架构、AI 能力、安全机制等问题。")
            else:
                st.markdown("您好，当前是 Qwen RAG 模式。我会先从项目文档中检索相关片段，再由 Qwen 生成答案，并展示引用依据。")
            st.caption("点击上方推荐问题，或直接在下方输入问题。")

    for msg in messages:
        with st.chat_message(msg.get("role", "assistant")):
            st.markdown(msg.get("content", ""))
            if msg.get("matched"):
                st.caption(f"匹配条目：{msg['matched']}")
            if msg.get("sources"):
                st.caption("来源：" + "；".join(f"`{s}`" for s in msg["sources"]))
            if msg.get("references"):
                with st.expander(f"召回依据（{len(msg['references'])}）", expanded=False):
                    for ref in msg["references"]:
                        st.markdown(
                            f"**[{ref['rank']}] {ref['source']} / {ref['section']}** "
                            f"（相似度 {ref['score']:.3f}）"
                        )
                        text = ref["text"]
                        st.caption(text[:600] + ("..." if len(text) > 600 else ""))
            if msg.get("error"):
                st.caption("本次回答未能正常完成，可切换“稳定问答”模式继续演示。")

    userQuestion = st.chat_input("请输入问题，例如：项目有哪些亮点？")
    if userQuestion:
        if mode == "稳定问答":
            submit_project_qa(userQuestion)
        else:
            submit_project_rag(userQuestion)


def wrongBookAnalysis():
    st.subheader(":orange[A.I. 个人能力画像]", divider="rainbow")
    st.caption("数据来源: 错题集为主, 融合学习记录、题型设置、积分和考试辅助数据; 画像按员工唯一编号覆盖保存, 不保留历史画像")
    col1, col2 = st.columns([1, 3])
    with col1:
        AIModelName = st.radio("选择分析模型", ("通义千问", "Kimi", "DeepSeek"), horizontal=False, key="wrong_book_ai_model")
    with col2:
        st.markdown("**分析依据**: 错题章节、题型、题干、标准答案、用户答案、错误频次及已有解析为主；学习记录、题型设置、积分和考试结果作为辅助。\n\n点击“生成/更新画像”后，A.I. 返回结构化 JSON，系统保存画像并以 Markdown 展示。")

    savedProfile = getUserAbilityProfile(st.session_state[K.userName])
    if savedProfile:
        with st.expander("已保存的个人能力画像", expanded=False):
            st.caption(f"更新时间: {savedProfile.get('generatedAt', '未知')}")
            st.markdown(savedProfile.get("reportMarkdown", ""))

    if not st.button("生成/更新画像", type="primary", key="wrong_book_analyze"):
        return

    sql = (
        "SELECT m.ID, m.Question, m.qOption, m.qAnswer, m.qType, m.qAnalysis, m.userAnswer, m.WrongTime, m.StationCN, "
        "COALESCE("
        "(SELECT q.chapterName FROM questions q WHERE q.Question = m.Question AND q.qType = m.qType AND q.qAnswer = m.qAnswer AND q.StationCN = m.StationCN ORDER BY q.ID LIMIT 1), "
        "(SELECT '公共题库' FROM commquestions c WHERE c.Question = m.Question AND c.qType = m.qType AND c.qAnswer = m.qAnswer LIMIT 1), "
        "'未分类') AS chapterName "
        "FROM morepractise m WHERE m.userName = %s AND m.WrongTime >= 1 "
        "ORDER BY m.WrongTime DESC, chapterName, m.ID"
    )
    rows = execute_sql(cur, sql, (st.session_state[K.userName],))
    sourceText, hasSourceData = buildProfileDataSourceText(st.session_state[K.userName])
    if not rows and not hasSourceData:
        st.info("当前用户暂无错题和其他学习数据, 暂无法生成画像")
        return

    chapterStats = {}
    detailRows = []
    for row in rows:
        qid, question, qOption, qAnswer, qType, qAnalysis, userAnswer, wrongTime, stationCN, chapterName = row
        chapterName = str(chapterName or "未分类")
        qType = "" if qType is None else str(qType).strip()
        wrongTime = int(wrongTime or 0)
        stats = chapterStats.setdefault(chapterName, {"count": 0, "sum": 0, "max": 0, "stubborn": 0, "types": {}})
        stats["count"] += 1
        stats["sum"] += wrongTime
        stats["max"] = max(stats["max"], wrongTime)
        if wrongTime >= 3:
            stats["stubborn"] += 1
        typeName = qType or "未分类题型"
        stats["types"][typeName] = stats["types"].get(typeName, 0) + 1
        detailRows.append((chapterName, qType, question, qOption, qAnswer, userAnswer, qAnalysis, wrongTime, qid))

    sortedChapters = sorted(
        chapterStats.items(),
        key=lambda item: (-item[1]["sum"], -item[1]["stubborn"], -item[1]["count"], item[0])
    )
    totalWrong = len(rows)
    totalTimes = sum(stats["sum"] for stats in chapterStats.values())
    stubbornTotal = sum(1 for row in rows if int(row[7] or 0) >= 3)
    summary = (f"当前用户错题总数: {totalWrong} | 覆盖章节: {len(chapterStats)} | "
               f"错误频次合计: {totalTimes} | 高频错题: {stubbornTotal}")

    chapterLines = []
    for chapterName, stats in sortedChapters:
        typeText = "、".join(
            f"{typeName} {count}题"
            for typeName, count in sorted(stats["types"].items(), key=lambda item: (-item[1], item[0]))
        )
        topQuestions = [row for row in detailRows if row[0] == chapterName][:3]
        topText = "；".join(
            f"{str(row[2] or '').replace(chr(10), ' ')[:50]}(错误频次={row[7]})" for row in topQuestions
        )
        chapterLines.append(
            f"【章节: {chapterName}】错题数: {stats['count']} | 错误频次合计: {stats['sum']} | "
            f"平均错误频次: {stats['sum'] / stats['count']:.1f} | 最高错误频次: {stats['max']} | 高频错题: {stats['stubborn']}\n"
            f"题型分布: {typeText}\n"
            f"代表错题: {topText}"
        )

    detailLines = []
    for chapterName, qType, question, qOption, qAnswer, userAnswer, qAnalysis, wrongTime, qid in detailRows[:25]:
        stdText = demo3_format_answer(qType, qOption, qAnswer)
        userText = demo3_format_answer(qType, qOption, userAnswer)
        if qType in ("单选题", "多选题", "选择题"):
            optionText = " / ".join(
                f"{chr(65 + i)}. {option.strip()}"
                for i, option in enumerate(str(qOption or "").replace("；", ";").split(";"))
                if option.strip()
            )
        else:
            optionText = ""
        analysisText = "" if qAnalysis is None else str(qAnalysis).strip()[:800]
        detailLines.append(
            f"【错题ID {qid} | 章节: {chapterName} | 题型: {qType or '未分类题型'} | 错误频次: {wrongTime}】\n"
            f"题目: {question}\n"
            + (f"选项: {optionText}\n" if optionText else "")
            + f"标准答案(qAnswer): {qAnswer} -> {stdText}\n用户答案(userAnswer): {userAnswer} -> {userText}\n"
            + (f"解析: {analysisText}\n" if analysisText else "")
        )

    analysisText = (f"错题集概览: {summary}\n\n"
                    "章节汇总(按错误频次合计排序):\n" + "\n\n".join(chapterLines) + "\n\n"
                    "重点错题明细(按错误频次排序, 最多25道):\n" + "\n\n".join(detailLines))
    if sourceText:
        analysisText += "\n\n多源学习数据:\n" + sourceText

    mcol1, mcol2, mcol3, mcol4 = st.columns(4)
    mcol1.metric("错题数", totalWrong)
    mcol2.metric("覆盖章节", len(chapterStats))
    mcol3.metric("错误频次合计", totalTimes)
    mcol4.metric("高频错题(>=3)", stubbornTotal)
    st.title("错题章节 / 频次汇总")
    st.text_area("错题详情", value=summary + "\n\n" + "\n\n".join(chapterLines), height=300, key="wrong_book_chapter_text", label_visibility="collapsed")

    with st.spinner(f"正在使用 :red[{AIModelName}] 生成个人能力画像..."):
        profileJson = wrongBookProfileEvaluateJson_AI(analysisText, AIModelName)
    if not profileJson:
        st.error("画像生成失败, 请检查对应模型的 API 密钥配置或稍后重试")
        return
    if profileJson.get("_error"):
        st.error(profileJson.get("_error"))
        return

    profile = normalizeAbilityProfile(
        profileJson,
        st.session_state[K.userName],
        st.session_state[K.userCName],
        st.session_state[K.StationCN],
        analysisText,
    )
    savedProfile = saveUserAbilityProfile(profile)

    st.markdown("<style>"
                "div[data-testid='stMarkdownContainer'] h1,"
                "div[data-testid='stMarkdownContainer'] h2{font-size:1.2rem!important;line-height:1.6!important;margin:0.6rem 0 0.3rem!important}"
                "div[data-testid='stMarkdownContainer'] h3{font-size:1.1rem!important;margin:0.5rem 0 0.25rem!important}"
                "div[data-testid='stMarkdownContainer'] p,"
                "div[data-testid='stMarkdownContainer'] li{font-size:1.15rem!important;line-height:1.85!important}"
                "textarea{font-size:1.1rem!important;line-height:1.7!important}"
                "</style>", unsafe_allow_html=True)
    st.title("A.I. 个人能力画像报告 :blue[book] :chart_with_upwards_trend:")
    st.markdown(savedProfile.get("reportMarkdown", ""))


def displayUserManual():
    pdfFile = f"{DEMO}/ETest使用手册.pdf"
    with open(pdfFile, "rb") as f:
        pdf_bytes = f.read()
    st.download_button("下载使用手册", data=pdf_bytes, file_name=os.path.basename(pdfFile), mime="application/pdf")
    st.pdf(pdf_bytes, height=1000)


def get_station_ad_code(station):
    sql = """
        SELECT c.AD_code
        FROM stations s
        JOIN hf_cn_city c ON s.location_id = c.Location_ID
        WHERE s.Station = %s
    """
    row = execute_sql(cur, sql, (station,))
    return str(row[0][0]) if row and row[0][0] else None


def display_weather(city_code):
    if not city_code:
        st.warning("当前站室未配置天气城市编码")
        return
    weather_info = get_city_weather(city_code)
    if weather_info:
        st.markdown(f"#### {weather_info['city']} - 实时天气")
        #st.markdown(f"<div style='text-align:center; font-family:微软雅黑; color:#008080; font-size:18px;'>地区: {weather_info['city']} 天气: {weather_info['weather_icon']} 温度: {weather_info['temperature']} ℃ {weather_info['temp_icon']}</div>", unsafe_allow_html=True)
        #st.markdown(f"<div style='text-align:center; font-family:微软雅黑; color:#008080; font-size:18px;'>风向: {weather_info['winddirection']} 风力: {weather_info['windpower']} km/h {weather_info['wind_icon']} 湿度: {weather_info['humidity']}% {weather_info['humidity_icon']}</div>", unsafe_allow_html=True)
        wcol = st.columns(3)
        #wcol[0].metric('地区', weather_info['city'])
        wcol[0].metric(label='天气',value=f"{weather_info['weather']} {weather_info['weather_icon']}")
        wcol[1].metric(label='温度', value=f"{weather_info['temperature']} ℃ {weather_info['temp_icon']}")
        wcol[2].metric(label='湿度', value=f"{weather_info['humidity']}% {weather_info['humidity_icon']}")
        wcol[0].metric(label='风向', value=f"{weather_info['winddirection']}风")
        wcol[1].metric(label='风力', value=f"{weather_info['windpower']} km/s {weather_info['wind_icon']}")
        wcol[2].metric(label='数据更新时间', value=f"{weather_info['reporttime'][5:]}")
        # 设置度量卡片的样式
        style_metric_cards(border_left_color="#8581d9")


def ENCYPassword():
    st.subheader(":blue[密码加密]", divider="rainbow")
    st.markdown("**请输入要加密的密码**")
    pwd_input = st.text_input("请输入要加密的密码", placeholder="请输入要加密的密码", autocomplete="off")
    if pwd_input:
        enc_pwd = getUserEDKeys(pwd_input, "enc")
        st.markdown(f"**加密后的密码为: {enc_pwd}**")


conn = get_connection()
cur = conn.cursor()
_ensure_question_audit_column(conn, cur)

if st.session_state.get(K.pending_login_token):
    ls_set(LOGIN_TOKEN_KEY, st.session_state.pop(K.pending_login_token))

st.logo(f"{IMAGES}/etest-logo.png", icon_image=f"{IMAGES}/exam2.png", size="medium")

selected = None
if K.logged_in not in st.session_state:
    st.session_state[K.logged_in] = False
if not st.session_state[K.logged_in]:
    if st.session_state.pop(K.skip_login_restore, False):
        ls_remove(LOGIN_TOKEN_KEY)
        login()
    elif not restore_login_from_token():
        login()

if st.session_state[K.logged_in]:
    st.session_state[K.clockType] = bool(getParam("时钟样式", st.session_state[K.StationCN]))
    st.session_state[K.debug] = bool(getParam("测试模式", st.session_state[K.StationCN]))
    with st.sidebar:
        if st.session_state[K.clockType]:
            displaySmallTime()
        else:
            displaySmallClock()
        if st.session_state[K.examType] == "exam":
            examMenuItems = [
                sac.MenuItem('主页', icon='house'),
                sac.MenuItem('功能', icon='grid-3x3-gap', children=[
                    sac.MenuItem('选择考试', icon='list-task'),
                    sac.MenuItem('开始考试', icon='pencil-square'),
                ]),
            ]
            if st.session_state[K.userType] in ("admin", "supervisor"):
                examMenuItems.append(sac.MenuItem('管理', icon='gear', children=[
                    sac.MenuItem('培训看板', icon='bar-chart-line-fill'),
                    sac.MenuItem('数据录入', icon='database-add'),
                    sac.MenuItem('试题审核', icon='clipboard-check'),
                    sac.MenuItem('文件导出', icon='journal-arrow-down'),
                    sac.MenuItem('题库功能', icon='database-gear'),
                    sac.MenuItem('参数设置', icon='gear'),
                    sac.MenuItem('数据库备份', icon='database-down'),
                    ]))

            examMenuItems.extend([
                sac.MenuItem('账户', icon='person-gear', children=[
                    sac.MenuItem('密码修改', icon='key', disabled=True),
                    sac.MenuItem('登出', icon='box-arrow-right'),
                ]),
                sac.MenuItem('关于', icon='layout-wtf', children=[
                    #sac.MenuItem('Readme', icon='github'),
                    sac.MenuItem('知识库Q&A Demo', icon='robot'),
                    sac.MenuItem('使用手册', icon='question-diamond'),
                    sac.MenuItem('关于...', icon='link-45deg'),
                ]),
            ])
            selected = sac.menu(examMenuItems, open_all=True, height=500)
        elif st.session_state[K.examType] == "training":
            if st.session_state[K.userType] == "admin" or st.session_state[K.userType] == 'supervisor':
                selected = sac.menu([
                    sac.MenuItem('主页', icon='house'),
                    sac.MenuItem('功能', icon='grid-3x3-gap', children=[
                        sac.MenuItem('生成题库', icon='list-task'),
                        sac.MenuItem('题库练习', icon='pencil-square'),
                        sac.MenuItem('规章学习', icon='book'),
                    ]),
                    sac.MenuItem('智能练习', icon='magic', children=[
                        sac.MenuItem('个人画像', icon='person-badge'),
                        sac.MenuItem('一键练习', icon='lightning-charge'),
                        sac.MenuItem('推荐题单', icon='list-check'),
                        sac.MenuItem('专项练习卷', icon='file-earmark-richtext'),
                    ]),
                    sac.MenuItem('管理', icon='gear', children=[
                        sac.MenuItem('培训看板', icon='bar-chart-line-fill'),
                        sac.MenuItem('数据录入', icon='database-add'),
                        sac.MenuItem('试题审核', icon='clipboard-check'),
                        sac.MenuItem('文件导出', icon='journal-arrow-down'),
                        sac.MenuItem('题库功能', icon='database-gear'),
                        sac.MenuItem('参数设置', icon='gear'),
                        sac.MenuItem('数据库备份', icon='database-down'),
                        sac.MenuItem('规章录入', icon='journal-text'),
                    ]),
                    sac.MenuItem('信息', icon='info-circle', children=[
                        sac.MenuItem('学习信息', icon='book'),
                        sac.MenuItem('证书及榜单', icon='bookmark-star'),
                    ]),
                    sac.MenuItem('查询', icon='search', children=[
                        sac.MenuItem('信息查询', icon='info-lg'),
                        sac.MenuItem('用户状态', icon='people'),
                        sac.MenuItem('操作日志', icon='incognito'),
                    ]),
                    sac.MenuItem('账户', icon='person-gear', children=[
                        sac.MenuItem('密码修改', icon='key'),
                        sac.MenuItem('密码重置', icon='bootstrap-reboot'),
                        sac.MenuItem('密码加密', icon='lock'),
                        sac.MenuItem('人脸识别数据录入', icon='person-bounding-box'),
                        sac.MenuItem('登出', icon='box-arrow-right'),
                    ]),
                    sac.MenuItem('演示', icon='puzzle', children=[
                        sac.MenuItem('填空题Demo', icon='text-wrap'),
                        sac.MenuItem('简答题Demo', icon='chat-left-text'),
                        sac.MenuItem('练习评测Demo', icon='clipboard-check'),
                        sac.MenuItem('知识库Q&A Demo', icon='robot'),
                    ]),
                    sac.MenuItem('关于', icon='layout-wtf', children=[
                        sac.MenuItem('Changelog', icon='view-list'),
                        sac.MenuItem('Readme', icon='github'),
                        sac.MenuItem('使用手册', icon='question-diamond'),
                        sac.MenuItem('关于...', icon='link-45deg'),
                    ]),
                ], height=520)
            elif st.session_state[K.userType] == "user":
                selected = sac.menu([
                    sac.MenuItem('主页', icon='house'),
                    sac.MenuItem('功能', icon='grid-3x3-gap', children=[
                        sac.MenuItem('生成题库', icon='list-task'),
                        sac.MenuItem('题库练习', icon='pencil-square'),
                        sac.MenuItem('规章学习', icon='book'),
                    ]),
                    sac.MenuItem('智能练习', icon='magic', children=[
                        sac.MenuItem('个人画像', icon='person-badge'),
                        sac.MenuItem('一键练习', icon='lightning-charge'),
                        sac.MenuItem('推荐题单', icon='list-check'),
                        sac.MenuItem('专项练习卷', icon='file-earmark-richtext'),
                    ]),
                    sac.MenuItem('信息', icon='info-circle', children=[
                        sac.MenuItem('学习信息', icon='book'),
                        sac.MenuItem('证书及榜单', icon='bookmark-star'),
                    ]),
                    sac.MenuItem('账户', icon='person-gear', children=[
                        sac.MenuItem('密码修改', icon='key'),
                        sac.MenuItem('登出', icon='box-arrow-right'),
                    ]),
                    sac.MenuItem('关于', icon='layout-wtf', children=[
                        sac.MenuItem('Changelog', icon='view-list'),
                        sac.MenuItem('Readme', icon='github'),
                        sac.MenuItem('知识库Q&A Demo', icon='robot'),
                        sac.MenuItem('使用手册', icon='question-diamond'),
                        sac.MenuItem('关于...', icon='link-45deg'),
                    ]),
                ], height=520)
        if st.session_state[K.userType] == "supervisor":
            spv = getAllStations()
            st.session_state[K.StationCN] = st.selectbox("请选择站室", options=spv[0], index=spv[1])
            sql = f"UPDATE users set StationCN = '{st.session_state[K.StationCN]}' where userName = {st.session_state[K.userName]}"
            execute_sql_and_commit(conn, cur, sql)
            preExamTypeIndex = 0
            if st.session_state[K.examType] == "training":
                preExamTypeIndex = 0
            elif st.session_state[K.examType] == "exam":
                preExamTypeIndex = 1
            tmpExamType = st.selectbox("请选择模式类型", options=["练习", "考试"], index=preExamTypeIndex)
            if tmpExamType == "练习":
                st.session_state[K.examType] = "training"
                st.session_state[K.examName] = "练习题库"
                st.session_state[K.examRandom] = True
            elif tmpExamType == "考试":
                st.session_state[K.examType] = "exam"
                st.session_state[K.examRandom] = bool(getParam("考试题库每次随机生成", st.session_state[K.StationCN]))
        st.write(f"### 姓名: :orange[{st.session_state[K.userCName]}] 站室: :orange[{st.session_state[K.StationCN]}]")
        st.caption("📢:red[**考试时请不要刷新页面！**]")
        verinfo, verLM, likeCM = getAppVerInfo()
        st.caption(f"Ver.{APP_VERSION}.{verinfo}")
        #st.caption("**请使用 :red[[登出]] 功能退出页面, 否则会影响下次登录**")
    if selected != "密码重置" and selected != "用户状态" and selected != "操作日志":
        st.session_state[K.userPwRecheck] = False
    if selected == "主页":
        # 版本统计已由 getAppVerInfo() 在本次重跑内统一刷新
        #displayAppInfo(400)
        displayAppInfo_static()
        display_weather(get_station_ad_code(st.session_state[K.StationCN]))
        st.divider()
        #displayVisitCounter()
        displayVisitCounter_static()
    elif selected == "生成题库" or selected == "选择考试":
        if st.session_state[K.examType] == "training":
            #st.write("### :red[生成练习题库]")
            #st.markdown("<font face='微软雅黑' color=blue size=20><center>**生成练习题库**</center></font>", unsafe_allow_html=True)
            st.markdown("### <font face='微软雅黑' color=teal><center>生成练习题库</center></font>", unsafe_allow_html=True)
        elif st.session_state[K.examType] == "exam":
            #st.markdown("<font face='微软雅黑' color=red size=20><center>**选择考试**</center></font>", unsafe_allow_html=True)
            st.markdown("### <font face='微软雅黑' color=red><center>选择考试</center></font>", unsafe_allow_html=True)
        if not st.session_state[K.examChosen] or not st.session_state[K.calcScore]:
            sql = "UPDATE verinfo set pyLM = 0 where pyFile = 'chapterChosenType'"
            execute_sql_and_commit(conn, cur, sql)
            training()
        else:
            st.error("你不能重复选择考试场次")
    elif selected == "规章学习":
        regUI.regLearnPage(conn, cur)
    elif selected == "规章录入":
        if st.session_state[K.userType] in ("admin", "supervisor"):
            regUI.regAdminPage(conn, cur)
        else:
            st.error("无权访问")
    elif selected == "一键练习":
        smartTraining()
    elif selected == "推荐题单":
        recommendedQuestions()
    elif selected == "专项练习卷":
        specialPractice()
    elif selected == "题库练习" or selected == "开始考试":
        if st.session_state[K.examType] == "exam":
            updateActionUser(st.session_state[K.userName], "考试", st.session_state[K.loginTime])
        elif st.session_state[K.examType] == "training":
            updateActionUser(st.session_state[K.userName], "练习", st.session_state[K.loginTime])
        if K.confirmSubmit not in st.session_state:
            st.session_state[K.confirmSubmit] = False
        if K.examFinalTable in st.session_state and K.examName in st.session_state and not st.session_state[K.confirmSubmit]:
            sql = f"SELECT userName, examName from examresult GROUP BY userName, examName HAVING Count(examName) >= {st.session_state[K.examLimit]} and userName = {st.session_state[K.userName]} and examName = '{st.session_state[K.examName]}'"
            if not execute_sql(cur, sql) or st.session_state[K.examType] == "training":
                if st.session_state.pop(K.forceSubmit, False):
                    st.warning("⚠️ 考试时间已到, 系统已强制交卷")
                if st.session_state[K.calcScore]:
                    calcScore()
                # 交卷弹窗由主脚本打开, 避开 fragment 内 dialog
                if st.session_state.pop(K.pendingSubmit, False):
                    submit_dialog(buildSubmitPrompt())
                # 倒计时在主脚本渲染: 作答只重跑答题区 fragment, 不会重载计时器 iframe
                renderExamCountdownBar()
                renderExamArea()
            elif st.session_state[K.examType] == "exam":
                st.info("你本场考试已达到次数限制, 无法再次进行, 如有疑问请联系管理员", icon="ℹ️")
        else:
            if st.session_state[K.examType] == "training":
                st.info("请先生成新的题库", icon="ℹ️")
            elif st.session_state[K.examType] == "exam":
                st.info("请先选择考试场次并点击开始考试", icon="ℹ️")
    elif selected == "培训看板":
        trainingDashboard()
    elif selected == "数据录入":
        st.subheader(":orange[基础数据录入]", divider="violet")
        selectFunc = st.selectbox("请选择数据表", ["考试场次", "站室", "用户"], index=None, help="请选择数据表")
        stationCName = getStationCNALL()
        if selectFunc == "考试场次":
            buttonAdd = st.button("新增")
            if buttonAdd:
                addExamIDD()
        elif selectFunc == "站室":
            buttonAdd = st.button("新增")
            if buttonAdd:
                addStation()
        elif selectFunc == "用户":
            buttonAdd = st.button("新增")
            if buttonAdd:
                addUser()
        if selectFunc is not None:
            updateActionUser(st.session_state[K.userName], f"添加{selectFunc}", st.session_state[K.loginTime])
    elif selected == "试题审核":
        quesModify()
    elif selected == "数据库备份":
        dbBackup()
    elif selected == "文件导出":
        dboutput()
    elif selected == "题库功能":
        dbfunc()
    elif selected == "参数设置":
        st.subheader(":green[系统参数设置]")
        updateActionUser(st.session_state[K.userName], "设置系统参数", st.session_state[K.loginTime])
        with st.expander("# :blue[考试参数设置]"):
            col1, col2, col3, col4 = st.columns(4)
            col5, col6, col7 = st.columns(3)
            sql = f"SELECT paramName, param, ID from setup_{st.session_state[K.StationCN]} where paramType = 'exam' order by ID"
            rows = execute_sql(cur, sql)
            for row in rows:
                if row[0] == "单题分值":
                    quesScore = row[1]
                if row[0] == "考题总数":
                    quesTotal = row[1]
                if row[0] == "单选题数量":
                    col1.slider(row[0], min_value=0, max_value=100, value=row[1], key=f"dasetup_{row[2]}")
                elif row[0] == "多选题数量":
                    col2.slider(row[0], min_value=0, max_value=100, value=row[1], key=f"dasetup_{row[2]}")
                elif row[0] == "判断题数量":
                    col3.slider(row[0], min_value=0, max_value=100, value=row[1], key=f"dasetup_{row[2]}")
                elif row[0] == "填空题数量":
                    col4.slider(row[0], min_value=0, max_value=100, value=row[1], key=f"dasetup_{row[2]}")
                elif row[0] == "单题分值":
                    col5.number_input(row[0], min_value=1, max_value=5, value=row[1], key=f"dasetup_{row[2]}", help="所有题型统一分值")
                elif row[0] == "考题总数":
                    col6.number_input(row[0], min_value=10, max_value=120, value=row[1], key=f"dasetup_{row[2]}", help="仅对考试有效, 练习模式不受限制")
                elif row[0] == "合格分数线":
                    st.slider(row[0], min_value=60, max_value=100, value=row[1], step=10, key=f"dasetup_{row[2]}", help=f"建议为{int(quesScore * quesTotal * 0.8)}分")
                elif row[0] == "同场考试次数限制":
                    col7.number_input(row[0], min_value=1, max_value=5, value=row[1], key=f"dasetup_{row[2]}", help="最多5次")
                elif row[0] == "考试题库每次随机生成":
                    st.toggle(row[0], value=bool(row[1]), key=row[0])
                    updateSwitchOption(row[0])
                elif row[0] == "考试时间":
                    st.slider(row[0], min_value=30, max_value=150, value=row[1], step=15, key=f"dasetup_{row[2]}", help="建议为60-90分钟")
                elif row[0] == "使用大模型评判错误的填空题答案":
                    st.toggle(row[0], value=bool(row[1]), key=row[0])
                    updateSwitchOption(row[0])
                else:
                    st.slider(row[0], min_value=1, max_value=150, value=row[1], key=f"dasetup_{row[2]}")
            updateDA = st.button("考试参数更新", on_click=updateDAParam, args=("考试",))
        with st.expander("# :red[章节权重设置]"):
            sql = "SELECT chapterName, examChapterRatio, ID from questionaff where chapterName <> '公共题库' and chapterName <> '错题集' and StationCN = '" + st.session_state[K.StationCN] + "'"
            rows = execute_sql(cur, sql)
            if rows:
                sql = "SELECT chapterName, examChapterRatio, ID from questionaff where chapterName = '公共题库' and StationCN = '" + st.session_state[K.StationCN] + "'"
                row = execute_sql(cur, sql)[0]
                st.slider(row[0], min_value=0, max_value=10, value=row[1], key=f"crsetup_{row[2]}", help="权重越大的章节占比越高")
                sql = "SELECT chapterName, examChapterRatio, ID from questionaff where chapterName = '错题集' and StationCN = '" + st.session_state[K.StationCN] + "'"
                row = execute_sql(cur, sql)[0]
                st.slider(row[0], min_value=0, max_value=10, value=row[1], key=f"crsetup_{row[2]}", help="仅在练习题库中有效")
                for row in rows:
                    st.slider(row[0], min_value=0, max_value=10, value=row[1], key=f"crsetup_{row[2]}", help="权重越大的章节占比越高")
                st.button("章节权重更新", on_click=updateCRExam)
            else:
                st.info("该站室没有可设置章节")
        with st.expander("# :green[题型设置]"):
            sql = f"SELECT paramName, param from setup_{st.session_state[K.StationCN]} where paramType = 'questype' order by ID"
            rows = execute_sql(cur, sql)
            for row in rows:
                st.toggle(row[0], value=bool(row[1]), key=row[0])
                updateSwitchOption(row[0])
        with st.expander("# :violet[导出文件字体设置]"):
            col20, col21, col22 = st.columns(3)
            sql = f"SELECT paramName, param, ID from setup_{st.session_state[K.StationCN]} where paramType = 'fontsize' order by ID"
            rows = execute_sql(cur, sql)
            for row in rows:
                if row[0] == "抬头字体大小":
                    col20.number_input(row[0], min_value=8, max_value=32, value=row[1], key=f"dasetup_{row[2]}", help="题库导出至Word文件中的字体大小")
                elif row[0] == "题型字体大小":
                    col21.number_input(row[0], min_value=8, max_value=32, value=row[1], key=f"dasetup_{row[2]}")
                elif row[0] == "题目字体大小":
                    col22.number_input(row[0], min_value=8, max_value=32, value=row[1], key=f"dasetup_{row[2]}")
                elif row[0] == "选项字体大小":
                    col20.number_input(row[0], min_value=8, max_value=32, value=row[1], key=f"dasetup_{row[2]}")
                elif row[0] == "复核信息字体大小":
                    col21.number_input(row[0], min_value=8, max_value=32, value=row[1], key=f"dasetup_{row[2]}")
            updateDA = st.button("字体设置更新", on_click=updateDAParam, args=("字体设置",))
        with st.expander("# :orange[其他设置]"):
            sql = f"SELECT paramName, param, ID from setup_{st.session_state[K.StationCN]} where paramType = 'others' order by ID"
            rows = execute_sql(cur, sql)
            for row in rows:
                if row[0] == "显示考试时间" or row[0] == "A.I.答案解析更新至题库" or row[0] == "测试模式":
                    st.toggle(row[0], value=bool(row[1]), key=row[0])
                    updateSwitchOption(row[0])
                elif row[0] == "时钟样式":
                    st.toggle(row[0], value=bool(row[1]), key=row[0], help="开启=翻牌，关闭=数字")
                    updateSwitchOption(row[0])
            AIModel, AIModelIndex = [], 0
            sql = f"SELECT paramName, param, ID from setup_{st.session_state[K.StationCN]} where paramName like '%大模型' and paramType = 'others' order by ID"
            rows = execute_sql(cur, sql)
            for index, value in enumerate(rows):
                AIModel.append(value[0])
                if value[1] == 1:
                    AIModelIndex = index
            st.radio("选择LLM大模型", options=AIModel, index=AIModelIndex, key="AIModel", horizontal=True, on_change=updateAIModel, help="DeepSeek擅长数理逻辑推理拆解；通义千问综合均衡、多模态与业务解析能力突出；Kimi优势在于长文档内的内容解析与原文溯源。")
        st.divider()
        buttonReset = st.button("重置所有设置", type="primary")
        if buttonReset:
            buttonConfirm = st.button("确认重置", type="secondary", on_click=setupReset)
            updateActionUser(st.session_state[K.userName], "重置所有设置", st.session_state[K.loginTime])
    elif selected == "信息查询":
        st.subheader(":violet[信息查询]", divider="orange")
        selectFunc = st.selectbox("查询项目", ["考试信息", "未参加考试人员", "答题解析"], index=None)
        if selectFunc == "考试信息":
            queryExamResult()
        elif selectFunc == "未参加考试人员":
            queryExamResultUsers()
        elif selectFunc == "答题解析":
            queryExamName = st.selectbox("请选择考试场次", ["练习题库", "错题集"], index=0)
            if queryExamName:
                if queryExamName == "错题集":
                    tablename = "morepractise"
                else:
                    tablename = f"exam_final_{st.session_state[K.StationCN]}_{st.session_state[K.userName]}_{queryExamName}"
                sql = ("SELECT TABLE_NAME FROM information_schema.TABLES "
                       "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = %s")
                tempTable = execute_sql(cur, sql, (tablename,))
                if tempTable:
                    queryExamAnswer(tablename)
                else:
                    st.info("暂无数据")
        if selectFunc is not None:
            updateActionUser(st.session_state[K.userName], f"查询{selectFunc}", st.session_state[K.loginTime])
    elif selected == "用户状态":
        userStatus()
    elif selected == "操作日志":
        displayKeyAction()
    elif selected == "学习信息":
        studyinfo()
    elif selected == "个人画像":
        wrongBookAnalysis()
    elif selected == "证书及榜单":
        userRanking()
    elif selected == "密码修改":
        changePassword()
    elif selected == "密码重置":
        resetPassword()
    elif selected == "密码加密":
        ENCYPassword()
    elif selected == "人脸识别数据录入":
        get_users_portrait()
    elif selected == "登出":
        logout()
    elif selected == "填空题Demo":
        demo1()
    elif selected == "简答题Demo":
        demo2()
    elif selected == "练习评测Demo":
        demo3()
    elif selected == "知识库Q&A Demo":
        demo4()
    elif selected == "Changelog":
        changelog()
    elif selected == "Readme":
        aboutReadme()
    elif selected == "使用手册":
        displayUserManual()
    elif selected == "关于...":
        aboutInfo()
