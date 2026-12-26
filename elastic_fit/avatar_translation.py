"""Offline avatar vocabulary and humanoid roles. No language service or project cache."""

import json
import re
import unicodedata


# Parent order also defines which missing links a partial skeleton may skip.
PARENT = {
    'Hips': None, 'Spine': 'Hips', 'Chest': 'Spine', 'Upper Chest': 'Chest',
    'Neck': 'Upper Chest', 'Head': 'Neck', 'Jaw': 'Head',
}
_WORDS = {
    '全ての親': 'Root', 'すべての親': 'Root', 'センター': 'Center', 'グルーブ': 'Groove',
    '下半身': 'Hips', '腰': 'Waist', '上半身': 'Spine', '上半身1': 'Spine', '上半身2': 'Chest',
    '上半身3': 'Upper Chest', '首': 'Neck', '頭': 'Head', 'あご': 'Jaw', '顎': 'Jaw',
    '両目': 'Eyes', '目': 'Eye', '瞳': 'Iris', '白目': 'Sclera', 'ハイライト': 'Highlight',
    '眉': 'Brow', '眉毛': 'Eyebrows', 'まゆげ': 'Eyebrows', 'まつ毛': 'Eyelashes', 'まつげ': 'Eyelashes',
    '鼻': 'Nose', '耳': 'Ear', '口': 'Mouth', '舌': 'Tongue', '唇': 'Lips', '歯': 'Teeth', '頬': 'Cheek',
    '肩': 'Shoulder', '腕': 'Arm', 'ひじ': 'Elbow', '肘': 'Elbow', '手首': 'Wrist', '手': 'Hand',
    '足': 'Leg', '脚': 'Leg', 'ひざ': 'Knee', '膝': 'Knee', '足首': 'Ankle', 'つま先': 'Toe', '爪先': 'Toe',
    '腕捩': 'Arm Twist', '手捩': 'Wrist Twist', '胸': 'Chest', '指': 'Finger', '爪': 'Nail',
    '体': 'Body', '身体': 'Body', 'からだ': 'Body', 'ボディ': 'Body', '顔': 'Face', '頭部': 'Head',
    '素体': 'Body', '肌': 'Skin', '皮膚': 'Skin', '肌色': 'Skin Tone', '髪': 'Hair', '髪の毛': 'Hair',
    '前髪': 'Bangs', '後髪': 'Back Hair', '後ろ髪': 'Back Hair', '横髪': 'Side Hair', 'ポニーテール': 'Ponytail',
    '髪飾り': 'Hair Accessory', 'リボン': 'Ribbon', '帽子': 'Hat', '眼鏡': 'Glasses', 'メガネ': 'Glasses',
    '服': 'Clothes', '洋服': 'Clothes', '衣装': 'Outfit', '制服': 'Uniform', '上着': 'Jacket', '下着': 'Underwear',
    'シャツ': 'Shirt', 'スカート': 'Skirt', 'ズボン': 'Pants', 'パンツ': 'Pants', 'ドレス': 'Dress',
    'ワンピース': 'Dress', 'コート': 'Coat', '袖': 'Sleeve', '靴': 'Shoes', '靴下': 'Socks', 'ブーツ': 'Boots',
    'ベルト': 'Belt', '手袋': 'Gloves', 'ネクタイ': 'Tie', '尻尾': 'Tail', 'しっぽ': 'Tail', '翼': 'Wings',
    '白': 'White', '黒': 'Black', '赤': 'Red', '青': 'Blue', '緑': 'Green', '黄': 'Yellow', 'ピンク': 'Pink',
    '本体': 'Body', '材質': 'Material', 'マテリアル': 'Material', 'メッシュ': 'Mesh', 'モデル': 'Model',
    '基本': 'Basis', '基準': 'Basis', 'ベース': 'Basis', '通常': 'Normal', '真面目': 'Serious',
    'あ': 'A', 'い': 'I', 'う': 'U', 'え': 'E', 'お': 'O', 'ん': 'N', 'あ2': 'A2',
    'まばたき': 'Blink', '瞬き': 'Blink', 'まばたき左': 'Blink Left', 'まばたき右': 'Blink Right',
    'ウィンク': 'Wink Left', 'ウィンク右': 'Wink Right', 'ウィンク2': 'Wink Left 2', 'ウィンク2右': 'Wink Right 2',
    '笑い': 'Smile', '笑顔': 'Smile', 'にこり': 'Grin', '困る': 'Troubled', '怒り': 'Angry', '悲しい': 'Sad',
    '泣き': 'Crying', '涙': 'Tears', 'びっくり': 'Surprised', '驚き': 'Surprised', '照れ': 'Blush',
    'なごみ': 'Relaxed', 'ジト目': 'Unimpressed', 'はぅ': 'Dizzy', '瞳小': 'Small Iris', '瞳大': 'Large Iris',
    '口角上げ': 'Mouth Corners Up', '口角下げ': 'Mouth Corners Down', '口開け': 'Mouth Open',
    '口閉じ': 'Mouth Closed', '目閉じ': 'Eyes Closed', '目開き': 'Eyes Open', '上': 'Up', '下': 'Down',
    '左': 'Left', '右': 'Right', '前': 'Front', '後': 'Back', '大': 'Large', '小': 'Small',
}
_ALIASES = {}


def _token(name):
    return re.sub(r'[\s_.\-]+', '', name).casefold()


def _roles():
    for role, aliases in {
        'Hips': ('pelvis', 'hip', 'bip pelvis'),
        'Spine': ('spine0', 'spine00', 'lowerback', 'abdomen'),
        'Chest': ('spine1', 'spine01', 'spine001', 'torso'),
        'Upper Chest': ('spine2', 'spine02', 'spine002'),
        'Neck': ('neck1', 'neck01'), 'Head': ('head1',), 'Jaw': (),
    }.items():
        for alias in (role, *aliases):
            _ALIASES[_token(alias)] = role
    for side, jp in (('Left', '左'), ('Right', '右')):
        letter = side[0]
        for part, parent, terms in (
            ('shoulder', 'Upper Chest', ('clavicle', 'collar', '肩')),
            ('arm', 'shoulder', ('upperarm', '腕', '上腕')), ('elbow', 'arm', ('forearm', 'lowerarm', 'ひじ', '肘', '前腕')),
            ('wrist', 'elbow', ('hand', '手首', '手')), ('leg', 'Hips', ('upleg', 'upperleg', 'thigh', '足', '脚', '太もも')),
            ('knee', 'leg', ('lowerleg', 'shin', 'calf', 'ひざ', '膝')),
            ('ankle', 'knee', ('foot', '足首')), ('toe', 'ankle', ('toes', 'toebase', 'ball', 'つま先', '爪先')),
            ('eye', 'Head', ('目',)),
        ):
            role = f'Eye_{letter}' if part == 'eye' else f'{side} {part}'
            PARENT[role] = parent if parent in PARENT else f'{side} {parent}'
            for term in (part, *terms):
                if not term.isascii():
                    _WORDS[jp + term] = role
                for key in (side + term, term + side, letter + term, term + letter):
                    _ALIASES[_token(key)] = role
        for finger, terms in (
            ('Thumb', ('親指',)), ('Index', ('人差指', '人指', '人差し指')),
            ('Middle', ('中指',)), ('Ring', ('薬指',)), ('Little', ('小指',)),
        ):
            parent = f'{side} wrist'
            for index in range(3):
                number = index if finger == 'Thumb' else index + 1
                role = f'{finger}{number}_{letter}'
                PARENT[role] = parent
                parent = role
                for term in terms:
                    _WORDS[f'{jp}{term}{number}'] = role
                for term in (('Little', 'Pinky') if finger == 'Little' else (finger,)):
                    for alias in (f'{side}Hand{term}{index + 1}', f'{term}0{index + 1}{letter}',
                                  f'{letter}{term}{("Proximal", "Intermediate", "Distal")[index]}'):
                        _ALIASES[_token(alias)] = role


_roles()
_JAPANESE = re.compile(r'[ぁ-ヿ一-鿿ｦ-ﾟ]+[0-9０-９]*')


def read_mapping(text):
    def unique(pairs):
        result = {}
        for old, new in pairs:
            if old in result or not old.strip() or not isinstance(new, str) or not new.strip():
                raise ValueError('Use each source name once. Enter a nonempty replacement name for each source.')
            if any(ord(c) < 32 for c in new) or len(new.encode('utf-8')) > 63:
                raise ValueError('Use names of at most 63 UTF-8 bytes without control characters.')
            result[old] = new
        return result

    try:
        result = json.loads(text, object_pairs_hook=unique) if text.strip() else {}
    except (json.JSONDecodeError, RecursionError) as exc:
        raise ValueError('Enter a JSON object such as {"顔": "Face"}.') from exc
    if not isinstance(result, dict):
        raise ValueError('Enter a JSON object of source and replacement names.')
    return result


def _word(match):
    # Keep an unknown word intact instead of translating an unrelated syllable.
    token = unicodedata.normalize('NFKC', match.group())
    if token in _WORDS:
        return _WORDS[token]
    word = token.rstrip('0123456789')
    suffix = token[len(word):]
    if suffix and word in _WORDS:
        return _WORDS[word] + suffix
    for i in range(len(word) - 1, 0, -1):
        if word[:i] in _WORDS and word[i:] in _WORDS:
            return _WORDS[word[:i]] + ' ' + _WORDS[word[i:]] + suffix
    return match.group()


def translate(name, overrides, *, humanoid=False):
    if name in overrides:
        return overrides[name]
    normalized = unicodedata.normalize('NFKC', name)
    if humanoid:
        stem = normalized.rsplit(':', 1)[-1]
        stem = re.sub(r'^(?:mixamorig\d*|ValveBiped[._]Bip\d*|Bip\d+|J_(?:Bip|Adj)(?:_C_)?|DEF)[._ -]*', '', stem, flags=re.I)
        role = _ALIASES.get(_token(stem))
        if role:
            return role
        if stem in _WORDS:
            return _WORDS[stem]
    # Match numbered expressions as a whole before translating their parts.
    # Blender's duplicate suffix is not part of the expression name.
    stem, dot, suffix = normalized.rpartition('.')
    if dot and suffix.isdecimal() and stem in _WORDS:
        return _WORDS[stem] + dot + suffix
    return _WORDS.get(normalized) or _JAPANESE.sub(_word, name)
