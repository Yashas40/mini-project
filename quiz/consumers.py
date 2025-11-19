from channels.generic.websocket import AsyncJsonWebsocketConsumer
from asgiref.sync import sync_to_async
from .models import QuizSession, Question, SessionQuestion, PlayerScore, CustomUser
from .views import generate_mcq_questions, generate_questions
import json

# Simple in-memory room state for development (single-process only).
ROOMS = {}


class QuizConsumer(AsyncJsonWebsocketConsumer):
    async def connect(self):
        await self.accept()
        self.room_name = None
        self.player = None

    async def disconnect(self, close_code):
        if self.room_name:
            room = ROOMS.get(self.room_name)
            if room:
                # remove player
                room['players'] = [p for p in room['players'] if p != self.player]
                # broadcast leave
                await self.channel_layer.group_send(self.room_name, {
                    'type': 'broadcast',
                    'event': 'player_left',
                    'data': {'player': self.player, 'players': room['players']}
                })

    async def receive_json(self, content, **kwargs):
        action = content.get('action')
        if action == 'create':
            await self.handle_create(content)
        elif action == 'join':
            await self.handle_join(content)
        elif action == 'answer':
            await self.handle_answer(content)
        elif action == 'leave':
            await self.close()
        else:
            await self.send_json({'error': 'Unknown action'})

    async def handle_create(self, content):
        # Create a multiplayer session and questions
        num_questions = int(content.get('num_questions', 5))
        topics = content.get('topics', []) or []
        player_name = content.get('player', 'player1')

        # create DB session and questions in sync
        session = await sync_to_async(QuizSession.objects.create)(
            session_type='multiplayer', max_players=2, time_limit=15, status='waiting'
        )

        # generate questions (use fallback)
        questions_data = await sync_to_async(generate_mcq_questions)(num_questions, topics, 'mixed', 15)

        question_objs = []
        for q in questions_data:
            q_text = q.get('payload', {}).get('prompt') or q.get('question_text') or q.get('payload', {}).get('description') or 'Question'
            opts = q.get('payload', {}).get('options') or q.get('options') or []
            correct = q.get('correct_answer', None)
            if correct is None:
                letter = q.get('hidden_answer', {}).get('correct_option_id')
                if isinstance(letter, str) and len(letter) == 1 and letter.isalpha():
                    try:
                        correct = ord(letter.upper()) - 65
                    except Exception:
                        correct = None

            question_obj = await sync_to_async(Question.objects.create)(
                question_text=q_text,
                question_type='multiple_choice',
                difficulty=q.get('difficulty', 'medium'),
                options=opts,
                correct_answer=correct,
                explanation=(q.get('hidden_answer', {}).get('explanation') or q.get('explanation') or ''),
                category=q.get('topic') or q.get('category') or 'General',
                is_ai_generated=False
            )
            question_objs.append(question_obj)

        # attach to session
        for i, question_obj in enumerate(question_objs):
            await sync_to_async(SessionQuestion.objects.create)(session=session, question=question_obj, order=i)

        await sync_to_async(session.save)()

        # create room state
        room_name = f'quiz_{session.id}'
        ROOMS[room_name] = {
            'session_id': session.id,
            'players': [player_name],
            'scores': {player_name: 0},
            'question_index': 0,
            'question_ids': [q.id for q in question_objs],
            'answers': {},
            'started': False
        }

        # join group
        self.room_name = room_name
        self.player = player_name
        await self.channel_layer.group_add(self.room_name, self.channel_name)

        # Send created event with a consistent {event, data: { ... }} shape
        await self.send_json({'event': 'created', 'data': {'room': room_name, 'session_id': session.id}})

        # notify group
        await self.channel_layer.group_send(self.room_name, {
            'type': 'broadcast', 'event': 'player_joined', 'data': {'player': player_name, 'players': ROOMS[room_name]['players']}
        })

    async def handle_join(self, content):
        room = content.get('room')
        player_name = content.get('player', 'player')
        if room not in ROOMS:
            await self.send_json({'event': 'error', 'message': 'Room not found'})
            return

        ROOMS[room]['players'].append(player_name)
        ROOMS[room]['scores'][player_name] = 0

        self.room_name = room
        self.player = player_name
        await self.channel_layer.group_add(self.room_name, self.channel_name)

        await self.channel_layer.group_send(self.room_name, {
            'type': 'broadcast', 'event': 'player_joined', 'data': {'player': player_name, 'players': ROOMS[room]['players']}
        })

        # If two players present, start the game
        if len(ROOMS[room]['players']) >= 2 and not ROOMS[room]['started']:
            ROOMS[room]['started'] = True
            # mark session started
            session = await sync_to_async(QuizSession.objects.get)(id=ROOMS[room]['session_id'])
            await sync_to_async(session.start_session)()
            # send first question
            await self.send_question(room)

    async def handle_answer(self, content):
        room = content.get('room')
        player = content.get('player')
        selected = content.get('selected')
        if room not in ROOMS:
            await self.send_json({'event': 'error', 'message': 'Room not found'})
            return

        state = ROOMS[room]
        q_index = state['question_index']
        q_id = state['question_ids'][q_index]

        # load question and check correctness
        question = await sync_to_async(Question.objects.get)(id=q_id)
        is_correct = await sync_to_async(question.is_correct)(selected)

        if is_correct:
            state['scores'][player] = state['scores'].get(player, 0) + 1

        # record answer
        state['answers'].setdefault(q_index, set()).add(player)

        # broadcast this player's result
        await self.channel_layer.group_send(room, {
            'type': 'broadcast', 'event': 'answer_result', 'data': {'player': player, 'correct': is_correct}
        })

        # If all players answered, move to next question or finish
        if len(state['answers'].get(q_index, set())) >= len(state['players']):
            # advance index
            state['question_index'] += 1
            # if there is another question, send it, else finish
            if state['question_index'] < len(state['question_ids']):
                await self.send_question(room)
            else:
                # finish: compute results and broadcast
                results = state['scores']
                await self.channel_layer.group_send(room, {
                    'type': 'broadcast', 'event': 'finished', 'data': {'results': results}
                })

    async def send_question(self, room):
        state = ROOMS[room]
        q_index = state['question_index']
        q_id = state['question_ids'][q_index]
        question = await sync_to_async(Question.objects.get)(id=q_id)

        payload = {
            'id': question.id,
            'question_text': question.question_text,
            'options': question.options,
            'time_limit': state.get('time_limit', 15),
            'order': q_index + 1,
            'total': len(state['question_ids'])
        }

        # reset answers for this question
        state['answers'][q_index] = set()

        await self.channel_layer.group_send(room, {
            'type': 'broadcast', 'event': 'question', 'data': payload
        })

    async def broadcast(self, event):
        # Generic broadcaster
        await self.send_json({'event': event.get('event'), 'data': event.get('data')})
