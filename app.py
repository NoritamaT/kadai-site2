from flask import Flask, render_template, request, redirect, url_for, session
from flask_socketio import SocketIO, emit, join_room
from flask_sqlalchemy import SQLAlchemy
from sqlalchemy import or_
import random
import string

# FlaskアプリとDB初期化
app = Flask(__name__)
app.secret_key = 'your_secret_key'
app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///data.db'
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
db = SQLAlchemy(app)
socketio = SocketIO(app)

# 部屋ごとの参加者リスト
room_users = {}

# 課題モデル
class RoomTask(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(200), nullable=False)
    description = db.Column(db.String(500), nullable=True)
    deadline = db.Column(db.String(100), nullable=True)
    priority = db.Column(db.String(10), nullable=False, default="中")  # ★追加
    pin = db.Column(db.String(6), nullable=False)
    created_by = db.Column(db.String(100), nullable=False)

class TaskCompletion(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    pin = db.Column(db.String(6), nullable=False)
    task_id = db.Column(db.Integer, nullable=False)
    nickname = db.Column(db.String(100), nullable=False)


# PINコード生成
def generate_pin(length=6):
    return ''.join(random.choices(string.digits, k=length))

# トップページ（部屋作成・参加）
@app.route('/', methods=['GET', 'POST'])
def index():
    if request.method == 'POST':
        nickname = request.form.get('nickname')
        if not nickname:
            return "ニックネームを入力してください", 400

        if 'create' in request.form:
            pin = generate_pin()
        elif 'join' in request.form:
            pin = request.form.get('pin')
            if not pin:
                return "PINコードを入力してください", 400

        if pin not in room_users:
            room_users[pin] = []
        if nickname not in room_users[pin]:
            room_users[pin].append(nickname)

        session['nickname'] = nickname
        session['pin'] = pin

        return redirect(url_for('room', pin=pin))

    return render_template('index.html')

# 部屋ページ
@app.route('/room/<pin>')
def room(pin):
    nickname = session.get('nickname')
    if not nickname or pin not in room_users or nickname not in room_users[pin]:
        return redirect(url_for('index'))

    sort = request.args.get('sort', 'deadline')
    filter_type = request.args.get('filter', 'all')
    keyword = request.args.get('keyword', '').strip()
    tasks_query = RoomTask.query.filter_by(pin=pin)

    # 並び替えクエリ

    if keyword:
        tasks_query = tasks_query.filter(
            or_(
                RoomTask.title.ilike(f"%{keyword}%"),
                RoomTask.description.ilike(f"%{keyword}%")
            )
        )

    if sort == 'priority':
    # データベースには "high" / "medium" / "low" が保存されている
        tasks_query = RoomTask.query.filter_by(pin=pin).order_by(
            db.case(
                (RoomTask.priority == 'high', 1),
                (RoomTask.priority == 'medium', 2),
                (RoomTask.priority == 'low', 3),
                else_=4
            )
        )
    else:
        tasks_query = RoomTask.query.filter_by(pin=pin).order_by(RoomTask.deadline)

    search_query = request.args.get('query', '').strip()

    if search_query:
        tasks_query = tasks_query.filter(
            or_(
                RoomTask.title.contains(search_query),
                RoomTask.description.contains(search_query)
            )
        )

    all_tasks = tasks_query.all()

    # 完了状況をチェック
    completions = {}
    for task in all_tasks:
        completed_users = TaskCompletion.query.filter_by(pin=pin, task_id=task.id).all()
        completions[task.id] = [c.nickname for c in completed_users]

    # フィルター処理
    if filter_type == 'complete':
        tasks = [task for task in all_tasks if nickname in completions[task.id]]
    elif filter_type == 'incomplete':
        tasks = [task for task in all_tasks if nickname not in completions[task.id]]
    else:
        tasks = all_tasks

    user_count = len(room_users[pin])

    return render_template('room.html', pin=pin, tasks=all_tasks,
                           completions=completions, user_count=user_count,
                           nickname=nickname, sort=sort, filter=filter_type)


    # 課題ごとの完了リスト
    completions = {}
    for task in all_tasks:
        completed_users = TaskCompletion.query.filter_by(pin=pin, task_id=task.id).all()
        completions[task.id] = [c.nickname for c in completed_users]

    return render_template('room.html', pin=pin, tasks=all_tasks,
                           completions=completions, user_count=user_count,
                           nickname=nickname, sort=sort)



# 課題追加
@app.route('/room/<pin>/add_task', methods=['POST'])
def add_task(pin):
    nickname = session.get('nickname')

    if not nickname:
        return redirect(url_for('index'))

    title = request.form.get('title')
    description = request.form.get('description')
    deadline = request.form.get('deadline')
    
    priority_map = {
        "大": "high",
        "中": "medium",
        "小": "low"
    }
    priority_map = {"大": "high", "中": "medium", "小": "low"}
    priority = priority_map.get(request.form.get('priority', '中'), 'medium')
    if not title:
        return "課題タイトルは必須です", 400

    new_task = RoomTask(title=title, description=description,
                        deadline=deadline, priority=priority, pin=pin, created_by=nickname)
    db.session.add(new_task)
    db.session.commit()

    socketio.emit('task_updated', to=pin)

    return redirect(url_for('room', pin=pin))



@app.route('/room/<pin>/complete/<int:task_id>', methods=['POST'])
def complete_task(pin, task_id):
    nickname = session.get('nickname')
    if not nickname:
        return redirect(url_for('index'))

    existing = TaskCompletion.query.filter_by(pin=pin, task_id=task_id, nickname=nickname).first()
    if existing:
        db.session.delete(existing)
    else:
        new_completion = TaskCompletion(pin=pin, task_id=task_id, nickname=nickname)
        db.session.add(new_completion)

    db.session.commit()

    # 🔽ここを追加：他のユーザーにも通知
    socketio.emit('task_updated', to=pin)

    return redirect(url_for('room', pin=pin))

@app.route('/room/<pin>/delete/<int:task_id>', methods=['POST'])
def delete_task(pin, task_id):
    nickname = session.get('nickname')
    task = RoomTask.query.get_or_404(task_id)

    if task.pin != pin or task.created_by != nickname:
        return "削除権限がありません", 403

    db.session.delete(task)
    db.session.commit()
    socketio.emit('task_updated', to=pin)
    return redirect(url_for('room', pin=pin))

@app.route('/room/<pin>/update_priority/<int:task_id>', methods=['POST'])
def update_priority(pin, task_id):
    nickname = session.get('nickname')
    if not nickname:
        return redirect(url_for('index'))

    new_priority = request.form.get('priority')
    if new_priority not in ['大', '中', '小']:
        return "無効な優先度です", 400

    task = RoomTask.query.get_or_404(task_id)

    # 部屋確認
    if task.pin != pin:
        return "不正な操作です", 403

    task.priority = new_priority
    db.session.commit()

    # 他ユーザーにも通知
    socketio.emit('task_updated', to=pin)

    return redirect(url_for('room', pin=pin))

# WebSocket：ユーザーが入室
@socketio.on('join')
def handle_join(data):
    pin = data['pin']
    join_room(pin)
    emit('user_list', room_users.get(pin, []), to=pin)

with app.app_context():
        db.create_all()  # データベース初期化

# メイン処理
#if __name__ == '__main__':
#   from flask_socketio import SocketIO
#   socketio.run(app, host='0.0.0.0', port=10000)

if __name__ == '__main__':
    socketio.run(app, host='0.0.0.0', port=5000, debug=True)