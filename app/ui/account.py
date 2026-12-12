# -*- coding: utf-8 -*-
"""用户编码查询、密码修改、重置与加密。"""
import re

import streamlit as st

from app.audit import updateKeyAction
from app.db import session
from app.state import K
from app.ui.login import logout, verifyUserPW
from commFunc import (execute_sql, execute_sql_and_commit, getUserEDKeys,
                      updateActionUser)


@st.fragment
def getUserCName(sUserName, sType="Digit"):
    _, cur = session()
    errorInfo = ""
    sqlParams = ()

    # 判断sType是否为"Digit"
    if sType.capitalize() == "Digit":
        # 使用正则表达式去除非数字和小数点字符
        cop = re.compile('[^0-9^.]')
        inputStr = cop.sub('', sUserName)
        # 如果原字符串长度与过滤后的字符串长度相等，说明原字符串只包含数字和小数点
        if len(sUserName) == len(inputStr):
            sql = "SELECT userCName, StationCN from users where userName = %s"
            sqlParams = (sUserName,)
        else:
            sql = ""
            errorInfo = "请输入纯数字用户编码"

    # 判断sType是否为"Str"
    elif sType.capitalize() == "Str":
        sql = "SELECT userCName, StationCN from users where userCName = %s"
        sqlParams = (sUserName,)

    # 其他情况
    else:
        sql = ""

    # 如果sql不为空
    if sql != "":
        rows = execute_sql(cur, sql, sqlParams)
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


def changePassword():
    # 显示密码修改页面标题
    conn, cur = session()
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
        sql = "SELECT ID from users where userName = %s and userPassword = %s"
        if execute_sql(cur, sql, (st.session_state[K.userName], oldPassword)):
            # 检查新密码和确认密码是否填写且一致
            if newPassword and confirmPassword and newPassword != "":
                if newPassword == confirmPassword:
                    # 确认修改按钮是否被点击
                    if buttonSubmit:
                        # 加密新密码
                        newPassword = getUserEDKeys(newPassword, "enc")
                        # 构造SQL更新语句，更新用户密码
                        sql = "UPDATE users set userPassword = %s where userName = %s"
                        # 执行SQL语句并提交
                        execute_sql_and_commit(conn, cur, sql,
                                               (newPassword, st.session_state[K.userName]))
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


def resetPassword():
    # 显示副标题和分隔线
    _, cur = session()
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
    conn, cur = session()
    rInfo = ""

    # 如果 rOption1 为真
    if rOption1:
        # 获取用户加密密钥
        resetPW = getUserEDKeys("1234", "enc")
        # 构建 SQL 更新语句
        sql = "UPDATE users SET userPassword = %s where userName = %s"
        # 执行 SQL 并提交
        execute_sql_and_commit(conn, cur, sql, (resetPW, rUserName))
        # 更新信息，表示密码已重置
        rInfo += "密码已重置为: 1234 / "
        # 更新操作日志
        updateKeyAction("密码重置")

    # 如果 rOption2 为真
    if rOption2:
        # 如果 rUserType 有值
        if rUserType:
            # 构建 SQL 更新语句，将用户类型更改为管理员
            sql = "UPDATE users SET userType = 'admin' where userName = %s"
            # 更新信息，表示账户类型已更改为管理员
            rInfo += "账户类型已更改为: 管理员 / "
            # 更新操作日志
            updateKeyAction("更改账户类型为管理员")
        else:
            # 构建 SQL 更新语句，将用户类型更改为普通用户
            sql = "UPDATE users SET userType = 'user' where userName = %s"
            # 更新信息，表示账户类型已更改为用户
            rInfo += "账户类型已更改为: 用户 / "
            # 更新操作日志
            updateKeyAction("更改账户类型为用户")
        # 执行 SQL 并提交
        execute_sql_and_commit(conn, cur, sql, (rUserName,))

    # 显示操作结果
    st.success(f"**{rInfo[:-3]}**")


def ENCYPassword():
    st.subheader(":blue[密码加密]", divider="rainbow")
    st.markdown("**请输入要加密的密码**")
    pwd_input = st.text_input("请输入要加密的密码", placeholder="请输入要加密的密码", autocomplete="off")
    if pwd_input:
        enc_pwd = getUserEDKeys(pwd_input, "enc")
        st.markdown(f"**加密后的密码为: {enc_pwd}**")
