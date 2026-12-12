# coding utf-8
import hashlib
import os
import time

os.environ.setdefault('OPENCV_VIDEOIO_PRIORITY_MSMF', '0')

import cv2
import face_recognition
import numpy as np

import dlib
from commFunc import execute_sql, execute_sql_and_commit

from app.db import session
from app.paths import DLIB_DIR, ID_PHOTOS, ensure_dir

# cSpell:ignoreRegExp /[^\s]{16,}/
# cSpell:ignoreRegExp /\b[A-Z]{3,15}\b/g
# cSpell:ignoreRegExp /\b[A-Z]\b/g


def face_login_cv(StationCN, only_user_name=None):
    _, cur = session()
    known_encoding, userName_Pack, file_hash_pack = load_face_data(StationCN, only_user_name)
    userName = None
    # 获取摄像头
    cap = cv2.VideoCapture(0)
    # 检查摄像头是否成功打开
    flag = cap.isOpened()
    i = 0

    while flag:
        # 读取一帧图像
        ret, frame = cap.read()

        # 显示图像
        #cv2.imshow("Face Recognize", frame)
        # 保存图片
        #filename = f"{ID_PHOTOS}/snapshot_{i}.jpg"
        #cv2.imwrite(filename, frame)
        result = face_compare(known_encoding, frame)
        if result[0] or i > 40:
            if result[0]:
                userName = userName_Pack[result[1]]
            break
        else:
            i += 1
            time.sleep(0.2)

    # 释放摄像头
    cap.release()
    # 关闭所有窗口
    #cv2.destroyAllWindows()

    if userName:
        sql = "SELECT userName, userCName, userType, StationCN from users where userName = %s"
        result = execute_sql(cur, sql, (userName,))
        return result

    return None


def clean_snapshot():
    for root, dirs, files in os.walk(f'{ID_PHOTOS}'):
        for file in files:
            if os.path.splitext(file)[1].lower() == '.jpg' and os.path.splitext(file)[0].startswith('snapshot_'):
                pathIn = os.path.join(root, file)
                os.remove(pathIn)


def face_compare(known_faces, face_image, pathIn=None, toleranceValue=0.45):
    if pathIn:
        face_image = face_recognition.load_image_file(pathIn)
    #clean_snapshot()
    face_locations = face_recognition.face_locations(face_image)
    tmp_encodings = face_recognition.face_encodings(face_image, face_locations, num_jitters=10, model='large')
    if tmp_encodings:
        unknown_encoding = tmp_encodings[0]
        results = face_recognition.compare_faces(known_faces, unknown_encoding, tolerance=toleranceValue)
        results_dist = face_recognition.face_distance(known_faces, unknown_encoding)
        all_results = []
        for index, is_match in enumerate(results):
            if is_match:
                all_results.append([results_dist[index], index])
        if all_results:
            all_results.sort()
            return True, all_results[0][1], all_results[0][0], results, results_dist
        return False, None, None

    return False, None, None


def update_face_data(filename=None):
    conn, cur = session()
    file_pack = []
    for root, dirs, files in os.walk(f'{ID_PHOTOS}'):
        for file in files:
            if os.path.splitext(file)[1].lower() == '.jpg' and not os.path.splitext(file)[0].startswith('snapshot_'):
                pathIn = os.path.join(root, file)
                if filename:
                    if os.path.normpath(pathIn) == os.path.normpath(filename):
                        file_pack.append(pathIn)
                        break
                else:
                    file_pack.append(pathIn)
    for pathIn in file_pack:
        face_data = ''
        userName = pathIn[pathIn.rfind('\\') + 1:-4]
        if userName.find('_') != -1:
            userName = userName[:userName.find('_')]
        file_hash = get_file_sha256(pathIn)
        sql = "SELECT ID from users_face_data where userName = %s and file_hash = %s"
        if not execute_sql(cur, sql, (userName, file_hash)):
            face_image = face_recognition.load_image_file(pathIn)
            face_locations = face_recognition.face_locations(face_image)
            tmp_encodings = face_recognition.face_encodings(face_image, face_locations, num_jitters=10, model='large')
            if tmp_encodings:
                face_data = ' '.join([str(item) for item in tmp_encodings[0].flatten()])
                sql = "SELECT userCName, StationCN from users where userName = %s"
                cur.execute(sql, (userName,))
                result = cur.fetchone()
                if result:
                    sql = """
                        INSERT INTO users_face_data (userName, userCName, face_data, StationCN, file_hash, img_filename)
                        VALUES (%s, %s, %s, %s, %s, %s)
                    """
                    cur.execute(sql, (
                        userName,
                        result[0],
                        face_data,
                        result[1],
                        file_hash,
                        pathIn
                    ))
                    conn.commit()
                    #print(userName, result[0], result[1], file_hash)
                else:
                    print(f'{pathIn} 获取用户信息失败! 请核对照片ID')
            else:
                os.remove(pathIn)
                print(f'{pathIn} 人脸数据获取失败, 照片已经删除!')


def get_file_sha256(file_path):
    sha256_hash = hashlib.sha256()
    with open(file_path, "rb") as f:
        for byte_block in iter(lambda: f.read(4096), b""):
            sha256_hash.update(byte_block)

    return sha256_hash.hexdigest()


def load_face_data(StationCN, only_user_name=None):
    _, cur = session()
    userName_pack, face_data_pack, file_hash_pack = [], [], []
    sql = "SELECT userName, face_data, file_hash FROM users_face_data where StationCN = %s"
    params = [StationCN]
    if only_user_name is not None:
        sql += " and userName = %s"
        params.append(only_user_name)
    rows = execute_sql(cur, sql, tuple(params))
    for row in rows:
        userName_pack.append(row[0])
        face_data_pack.append(np.array(row[1].split(), dtype=float))
        file_hash_pack.append(row[2])

    return face_data_pack, userName_pack, file_hash_pack


def face_login_webrtc(StationCN, frame, tolerance=0.45, only_user_name=None):
    _, cur = session()
    known_encoding, userName_Pack, file_hash_pack = load_face_data(StationCN, only_user_name)
    userName = None
    result = face_compare(known_encoding, frame, pathIn=frame, toleranceValue=tolerance)
    if result[0]:
        userName = userName_Pack[result[1]]

    if userName:
        sql = "SELECT userName, userCName, userType, StationCN from users where userName = %s"
        result = execute_sql(cur, sql, (userName,))
        return result

    return None


def face_recognize_webrtc(StationCN, frame, tolerance=0.45):
    known_encoding, userName_Pack, file_hash_pack = load_face_data(StationCN)
    user_name_distance = []
    result = face_compare(known_encoding, frame, pathIn=frame, toleranceValue=tolerance)
    if result[0]:
        draw_face_point(frame)
        for index, value in enumerate(result[3]):
            if value:
                user_name_distance.append((round(result[4][index], 3), userName_Pack[index], file_hash_pack[index]))
        user_name_distance.sort()

    return user_name_distance


def draw_face_point(img_file):
    # dlib预测器
    detector = dlib.get_frontal_face_detector()
    # 读入68点数据
    predictor = dlib.shape_predictor(f'{DLIB_DIR}/shape_predictor_68_face_landmarks.dat')

    # cv2读取图像
    img = imread_chinese(img_file)

    # 与人脸检测程序相同,使用detector进行人脸检测 dets为返回的结果
    dets = detector(img, 1)
    # 使用enumerate 函数遍历序列中的元素以及它们的下标
    # 下标k即为人脸序号
    # left：人脸左边距离图片左边界的距离 ；right：人脸右边距离图片右边界的距离
    # top：人脸上边距离图片上边界的距离 ；bottom：人脸下边距离图片下边界的距离
    for k, d in enumerate(dets):
        #print("dets{}".format(d))
        #print("Detection {}: Left: {} Top: {} Right: {} Bottom: {}".format(k, d.left(), d.top(), d.right(), d.bottom()))

        # 使用predictor进行人脸关键点识别 shape为返回的结果
        shape = predictor(img, d)
        # 获取第一个和第二个点的坐标（相对于图片而不是框出来的人脸）
        #print("Part 0: {}, Part 1: {} ...".format(shape.part(0),  shape.part(1)))

        # 绘制特征点
        for index, pt in enumerate(shape.parts()):
            #print('Part {}: {}'.format(index, pt))
            pt_pos = (pt.x, pt.y)
            cv2.circle(img, pt_pos, 2, (255, 0, 0), 1)
        # 在人脸框左上角添加序号
        cv2.putText(img, f"Face {k + 1}", (d.left(), d.top() - 10),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 255, 0), 1, lineType=cv2.LINE_AA)
        # 绘制头像框
        cv2.rectangle(img, (d.left(), d.top()), (d.right(), d.bottom()), (139, 134, 0), 2)

    cv2.imwrite(f'{img_file[:-4]}_point.jpg', img)


def imread_chinese(path):
    with open(path, 'rb') as f:
        data = f.read()
    img_array = np.frombuffer(data, dtype=np.uint8)
    img = cv2.imdecode(img_array, cv2.IMREAD_COLOR)

    return img


def open_local_camera():
    cap = cv2.VideoCapture(0)
    return cap if cap.isOpened() else None


def read_local_frame(cap):
    if cap is None:
        return None
    ret, frame = cap.read()
    return frame if ret else None


def save_local_frame(frame, userName):
    if frame is None or userName is None:
        return None
    ensure_dir(ID_PHOTOS)
    pic_file = f"{ID_PHOTOS}/{userName}_{int(time.time() * 1000)}.jpg"
    cv2.imwrite(pic_file, frame)
    return pic_file if os.path.exists(pic_file) else None


def release_local_camera(cap):
    if cap is not None:
        cap.release()


def capture_photo(userName):
    cap = open_local_camera()
    frame = read_local_frame(cap) if cap else None
    release_local_camera(cap)
    return save_local_frame(frame, userName)


cmd = 'setx OPENCV_VIDEOIO_PRIORITY_MSMF 0'
