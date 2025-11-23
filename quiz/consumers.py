from channels.generic.websocket import AsyncWebsocketConsumer
import json
import logging

logger = logging.getLogger(__name__)

# Simple in-memory store for rooms
ROOMS = {}

class QuizConsumer(AsyncWebsocketConsumer):
    async def connect(self):
        await self.accept()
        logger.info("WebSocket connected")

    async def disconnect(self, close_code):
        logger.info(f"WebSocket disconnected: {close_code}")

    async def receive(self, text_data=None, bytes_data=None):
        try:
            data = json.loads(text_data)
        except Exception:
            await self.send(text_data=json.dumps({"error": "invalid json"}))
            return

        action = data.get("action")
        if action == "create":
            await self.handle_create(data)
        elif action == "join":
            await self.handle_join(data)
        else:
            await self.send(text_data=json.dumps({"error": "unknown action"}))

    async def handle_create(self, data):
        room_name = f"room_{len(ROOMS) + 1}"
        ROOMS[room_name] = {
            "players": [data.get("player")],
            "num_questions": data.get("num_questions"),
            "topics": data.get("topics", []),
        }
        logger.info(f"Room created: {room_name}")
        await self.send(text_data=json.dumps({
            "event": "created",
            "room": room_name,
            "players": ROOMS[room_name]["players"]
        }))

    async def handle_join(self, data):
        room_name = data.get("room")
        player = data.get("player")
        if not room_name or room_name not in ROOMS:
            await self.send(text_data=json.dumps({"error": "Room does not exist"}))
            return
        
        room = ROOMS[room_name]
        if player not in room["players"]:
            room["players"].append(player)
            
        # Notify everyone in the room (simulated by iterating connected clients? No, we don't have a list of clients here easily without channel layer)
        # Since we are using InMemoryChannelLayer now, we CAN use channel layer!
        # But for now, let's just send back to the joining player to confirm it works.
        # Actually, since I enabled InMemoryChannelLayer, I CAN use group_send!
        # Let's try to use group_send again, as it should work with InMemoryChannelLayer.
        
        # Re-adding channel layer logic since we fixed the backend!
        self.room_name = room_name
        self.player_name = player
        await self.channel_layer.group_add(room_name, self.channel_name)
        
        await self.channel_layer.group_send(
            room_name,
            {
                "type": "player_joined",
                "players": room["players"],
                "player": player
            }
        )

    # Event handlers for group messages
    async def player_joined(self, event):
        await self.send(text_data=json.dumps({
            "event": "player_joined",
            "players": event["players"],
            "player": event["player"]
        }))

    async def created(self, event):
        await self.send(text_data=json.dumps({
            "event": "created",
            "room": event["room"],
            "players": event["players"]
        }))
