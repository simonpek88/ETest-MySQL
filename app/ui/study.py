# -*- coding: utf-8 -*-
"""学习统计、错题集、个人画像、证书与榜单。"""
import datetime
import os
import time

import folium
import nivo_chart as nc
import pandas as pd
import plotly.graph_objects as go
import pydeck as pdk
import streamlit as st
import streamlit_antd_components as sac
from folium.plugins import HeatMap, MiniMap
from PIL import Image, ImageDraw, ImageFont
from streamlit_extras.metric_cards import style_metric_cards
from streamlit_folium import st_folium
from streamlit_timeline import st_timeline

from app.audit import updateKeyAction
from app.db import session
from app.paths import CERT_IMAGES, FONTS, IMAGES, ensure_dir
from app.state import K, canUseOpenRouter
from app.services.openrouter_models import getOpenRouterModels, refreshOpenRouterModels
from app.ui.demo import demo3_format_answer
from app.ui.training import buildProfileDataSourceText
from app.services.ai_judge import wrongBookProfileEvaluateJson_AI
from app.services.ability_profile import (getUserAbilityProfile,
                                          normalizeAbilityProfile,
                                          saveUserAbilityProfile)
from commFunc import (execute_sql, execute_sql_and_commit, updateActionUser)


def ClearMP():
    buttonSubmit = st.button(f"清空 {st.session_state[K.userCName]} 错题集", type="primary")
    if buttonSubmit:
        bcArea = st.empty()
        with bcArea.container():
            st.button("确认清空", type="secondary", on_click=ClearMPAction, args=(bcArea,))


def ClearMPAction(bcArea):
    conn, cur = session()

    execute_sql_and_commit(conn, cur, "DELETE from morepractise where userName = %s",
                           (st.session_state[K.userName],))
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
    _, cur = session()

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
    _, cur = session()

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
    _, cur = session()

    timelineData, i = [], 1  # 初始化时间线数据和计数器
    # 构造SQL查询语句，获取指定站点和章节名的题目
    sql = ("SELECT chapterName from questionaff where StationCN = %s "
           "and chapterName <> '错题集' order by ID")
    rows = execute_sql(cur, sql, (st.session_state[K.StationCN],))
    for row in rows:
        # 判断章节名是否为"公共题库"，若不是则查询该章节的题目数量
        if row[0] != "公共题库":
            sql = "SELECT Count(ID) from questions where chapterName = %s"
            quesCount = execute_sql(cur, sql, (row[0],))[0][0]
        else:
            # 若章节名为"公共题库"，则查询公共题库的题目数量
            sql = "SELECT Count(ID) from commquestions"
            quesCount = execute_sql(cur, sql)[0][0]
        # 构造SQL查询语句，获取指定用户名和章节名的学习时间信息
        sql = ("SELECT startTime from studyinfo where userName = %s and chapterName = %s "
               "order by startTime")
        rows2 = execute_sql(cur, sql, (st.session_state[K.userName], row[0]))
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
    conn, cur = session()

    flagGener, flagInfo = False, True

    # 查询考试名称
    sql = ("SELECT examName from examidd where StationCN = %s "
           "and examName <> '练习题库' order by ID")
    rows = execute_sql(cur, sql, (st.session_state[K.StationCN],))

    for row in rows:
        # 查询考试结果
        sql = ("SELECT userCName, examScore, examDate, CertificateNum, ID from examresult "
               "where userName = %s and examName = %s and examPass = 1 "
               "order by examScore DESC limit 0, 1")
        rows2 = execute_sql(cur, sql, (st.session_state[K.userName], row[0]))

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
                    sql = "UPDATE examresult set CertificateNum = %s where ID = %s"
                    execute_sql_and_commit(conn, cur, sql, (maxCertNum, examDetail[4]))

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
    _, cur = session()

    sql = "SELECT examName from examidd where examName <> '练习题库' order by ID"
    # 执行SQL查询并获取结果
    rows = execute_sql(cur, sql)
    for row in rows:
        # 使用st.expander创建可折叠区域，默认不展开
        with st.expander(label=f"{row[0]}", expanded=False):
            # 创建6个等宽的列
            mcol1, mcol2, mcol3, mcol4, mcol5, mcol6 = st.columns(6)
            # 构建SQL查询语句，获取考试成绩前三名的用户信息
            sql = ("SELECT userCName, examScore, examDate from examresult "
                   "where examName = %s and examPass = 1 order by examScore DESC limit 0, 3")
            # 执行SQL查询并获取结果
            rows2 = execute_sql(cur, sql, (row[0],))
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
    _, cur = session()

    sql = ("SELECT Question, qOption, qAnswer, qType, qAnalysis, userAnswer, ID, WrongTime "
           "from morepractise where userAnswer <> '' and qAnswer <> userAnswer "
           "and userName = %s order by WrongTime DESC")
    rows = execute_sql(cur, sql, (st.session_state[K.userName],))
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
    conn, cur = session()

    sql = "DELETE from studyinfo where userName = %s"
    execute_sql_and_commit(conn, cur, sql, (st.session_state[K.userName],))
    st.success("学习记录已重置")
    updateKeyAction("重置学习记录")


def studyinfoDetail():
    # 创建三列布局
    _, cur = session()

    scol1, scol2, scol3 = st.columns(3)

    # 查询特定条件下的题目数量
    sql = ("SELECT Count(ID) from questionaff where StationCN = %s "
           "and chapterName <> '错题集' and chapterName <> '关注题集'")
    rows = execute_sql(cur, sql, (st.session_state[K.StationCN],))
    # 显示章节总计
    scol1.metric(label="章节总计", value=rows[0][0], help="包含公共题库, 不含错题集")

    # 查询特定条件下的题目数量
    sql = "SELECT Count(ID) from questions where StationCN = %s"
    ct1 = execute_sql(cur, sql, (st.session_state[K.StationCN],))[0][0]
    # 查询公共题库中的题目数量
    sql = "SELECT Count(ID) from commquestions"
    ct2 = execute_sql(cur, sql)[0][0]
    # 计算总题目数量
    ct = ct1 + ct2
    # 显示试题总计
    scol2.metric(label="试题总计", value=ct, help="包含公共题库, 不含错题集")

    # 查询已学习的试题数量
    sql = "SELECT Count(ID) from studyinfo where userName = %s"
    rows = execute_sql(cur, sql, (st.session_state[K.userName],))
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
            sql = ("SELECT Count(ID) from studyinfo where userName = %s "
                   "and chapterName = '公共题库'")
            cs = execute_sql(cur, sql, (st.session_state[K.userName],))[0][0]
            # 显示公共题库的完成进度
            st.progress(value=cs / ct, text=f":blue[公共题库] 已完成 :orange[{int((cs / ct) * 100)}%]")

        # 查询特定条件下的章节名称
        sql = ("SELECT chapterName from questionaff where StationCN = %s "
               "and chapterName <> '公共题库' and chapterName <> '错题集' order by ID")
        rows = execute_sql(cur, sql, (st.session_state[K.StationCN],))
        for row in rows:
            # 查询特定章节的题目数量
            sql = ("SELECT Count(ID) from questions where StationCN = %s and chapterName = %s")
            ct = execute_sql(cur, sql, (st.session_state[K.StationCN], row[0]))[0][0]
            if ct > 0:
                # 查询特定章节的已学习题目数量
                sql = ("SELECT Count(ID) from studyinfo where userName = %s and chapterName = %s")
                cs = execute_sql(cur, sql, (st.session_state[K.userName], row[0]))[0][0]
                # 显示各章节的完成进度
                st.progress(value=cs / ct, text=f":blue[{row[0]}] 已完成 :orange[{int((cs / ct) * 100)}%]")


def wrongBookAnalysis():
    _, cur = session()

    st.subheader(":orange[A.I. 个人能力画像]", divider="rainbow")
    st.caption("数据来源: 错题集为主, 融合学习记录、题型设置、积分和考试辅助数据; 画像按员工唯一编号覆盖保存, 不保留历史画像")
    modelOptions = ["通义千问", "Kimi", "DeepSeek"]
    if canUseOpenRouter():
        modelOptions.append("OpenRouter")
    col1, col2 = st.columns([2, 3])
    with col1:
        AIModelName = st.radio("选择分析模型", modelOptions, horizontal=False, key="wrong_book_ai_model")
        if AIModelName == "OpenRouter":
            orModels = getOpenRouterModels()
            orModel = st.selectbox("OpenRouter 模型", list(orModels.keys()), key="wrong_book_or_model")
            if st.button("刷新模型列表", key="wrong_book_or_refresh", help="重新获取 OpenRouter 最新模型"):
                refreshOpenRouterModels()
                st.rerun()
            AIModelName = f"OpenRouter / {orModels[orModel]}"
    with col2:
        st.markdown("**分析依据**: 错题章节、题型、题干、标准答案、用户答案、错误频次及已有解析为主；学习记录、题型设置、积分和考试结果作为辅助。\n\n点击“生成/更新画像”后，A.I. 返回结构化 JSON，系统保存画像并以 Markdown 展示。")

    savedProfile = getUserAbilityProfile(st.session_state[K.userName])
    if savedProfile:
        with st.expander("已保存的个人能力画像", expanded=False, key="saved_ability_profile"):
            st.html(
                "<style>"
                ".st-key-saved_ability_profile p, "
                ".st-key-saved_ability_profile li "
                "{font-size:1.15rem!important;line-height:1.85!important}"
                "</style>"
            )
            savedModelName = savedProfile.get("modelName") or "未知模型"
            st.markdown(
                f"**分析模型**：{savedModelName}　　**更新时间**：{savedProfile.get('generatedAt', '未知')}"
            )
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
    st.html(
        "<style>"
        ".st-key-wrong_book_chapter_text textarea "
        "{font-size:1.1rem!important;line-height:1.7!important}"
        "</style>"
    )
    st.text_area("错题详情", value=summary + "\n\n" + "\n\n".join(chapterLines), height=300, key="wrong_book_chapter_text", label_visibility="collapsed")

    with st.spinner(f"正在使用 :red[{AIModelName}] 生成个人能力画像..."):
        profileJson = wrongBookProfileEvaluateJson_AI(analysisText, AIModelName)
    if not profileJson:
        if AIModelName.startswith("OpenRouter / "):
            st.error("画像生成失败, 请检查 OpenRouter 配置和配额")
        else:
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
