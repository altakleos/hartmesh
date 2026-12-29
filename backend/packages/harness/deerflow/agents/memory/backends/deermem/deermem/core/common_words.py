"""Words that say too little, alone, to make a memory item fit a message.

English and Chinese. Words are compared as ``relevance.cut_words`` gives them:
folded, and Chinese either as jieba's words or, without jieba, as pairs of signs.
Text in another language has no list, so every word of it counts.
"""

from __future__ import annotations

# The last lines are what is left of "don't", "it's", "we'll" once cut at the apostrophe.
_ENGLISH = """
a an the this that these those there here
i me my mine we us our ours you your yours he him his she her hers it its they them their theirs
who whom whose which what when where why how whatever whenever wherever whichever whoever however
am is are was were be been being do does did doing done have has had having
will would shall should can cannot could may might must
and or nor but if then else than so because as while until although though whether
of to in on at by for from with without within into onto about over under between after before since during through against
not no yes too very also just only even still again ever never now
all any some each every both either neither other another such same more most less few many much own
one something someone anything everything nothing yet already thanks hello
up down out off
get got please
s t d m ll re ve don doesn didn isn aren wasn weren hasn haven hadn won wouldn shouldn couldn mustn
"""

# Single signs that carry grammar rather than a subject.
_CHINESE_SIGNS = "的了是在我你他她它们这那哪么什怎吗呢吧啊呀哦和与或及就都也还又再很太更最不没有个些之其为以于从到向对把被让给跟比但而且如果因所可能会应该着过地得等请问一几多少谁何时候样种件次位只才已将并则即却虽然能每该此"

# Words of two signs or more, as jieba cuts them or as the pairs come.
_CHINESE_WORDS = """
什么 怎么 怎样 怎么样 如何 为何 为什么 多少 哪里 哪儿 哪个 哪些 这个 那个 这些 那些 这里 那里 这样 那样 这么 那么
我们 你们 他们 她们 它们 咱们 自己 大家 时候 什么时候 何时
可以 可能 能够 应该 应当 是否 是不是 有没有 能不能 可不可以 是的 不是 没有 还是 或者 还有 就是 只是 但是 可是 不过
因为 所以 如果 虽然 然后 而且 并且 以及 已经 正在 一个 一些 一下 一样 一般 现在 知道 请问 麻烦 谢谢 你好 关于 对于 进行
非常 以后 之后 一起 通过 根据 除了 任何
"""

# Words with a subject of their own that happen to be made of two such signs. Not
# every one; without this they would be dropped as a pair.
_REAL_PAIRS = frozenset("得到 所得 会所 应对 对应 对比 地位 到位 因果 可可 才能 过时 过问".split())

_COMMON = frozenset(_ENGLISH.split()) | frozenset(_CHINESE_WORDS.split()) | frozenset(_CHINESE_SIGNS)
_SIGNS = frozenset(_CHINESE_SIGNS)


def is_common_word(word: str) -> bool:
    """Whether ``word`` does not count. A pair of two such signs does not either, unless it is a word of its own."""
    return word in _COMMON or (len(word) == 2 and word[0] in _SIGNS and word[1] in _SIGNS and word not in _REAL_PAIRS)
