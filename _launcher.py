
import sys, json, random
sys.path.insert(0, 'C:\\Users\\anish\\Desktop\\HACKLDN\\CombinedVer')
from quiz_game import run_game

with open('C:\\Users\\anish\\Desktop\\HACKLDN\\CombinedVer\\questions.json', encoding="utf-8") as fp:
    qs = json.load(fp)
random.shuffle(qs)
qs = qs[:4]

run_game(
    qs,
    camera_index=1,
    bank_id='local',
    bank_name='Local Questions',
    user_id='af8c1171-7c53-4afa-a406-c36be358d5a5',
    user_name='anishg2112@gmail.com',
    num_players=3,
    team_name='khaj',
    participant_names=['anishg2112@gmail.com', 'Player 2', 'Player 3'],
    participant_ids=['af8c1171-7c53-4afa-a406-c36be358d5a5', 'guest', 'guest']
)
