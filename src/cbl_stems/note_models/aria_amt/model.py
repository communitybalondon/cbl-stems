"""The network: Whisper's encoder-decoder shape, with 512 mel bins and its own vocabulary."""

import math

import torch
import torch.nn.functional as F
from torch import nn

MELS, STATE, HEADS, LAYERS = 512, 768, 12, 6
AUDIO_FRAMES, MAX_TOKENS = 1500, 4096
VOCABULARY = 3419


def _split(x):
    b, n, _ = x.shape
    return x.view(b, n, HEADS, STATE // HEADS).transpose(1, 2)


def _attend(q, k, v, causal=False):
    x = F.scaled_dot_product_attention(q, k, v, is_causal=causal)
    return x.transpose(1, 2).flatten(2)


class Attention(nn.Module):
    def __init__(self):
        super().__init__()
        for name in ("query", "key", "value", "out"):
            setattr(self, name, nn.Linear(STATE, STATE, bias=False))


def _mlp():
    return nn.Sequential(nn.Linear(STATE, STATE * 4, bias=False), nn.GELU(), nn.Linear(STATE * 4, STATE, bias=False))


class EncoderBlock(nn.Module):
    def __init__(self):
        super().__init__()
        self.attn, self.attn_ln = Attention(), nn.LayerNorm(STATE)
        self.mlp, self.mlp_ln = _mlp(), nn.LayerNorm(STATE)

    def forward(self, x):
        h, a = self.attn_ln(x), self.attn
        x = x + a.out(_attend(_split(a.query(h)), _split(a.key(h)), _split(a.value(h))))
        return x + self.mlp(self.mlp_ln(x))


class DecoderBlock(nn.Module):
    def __init__(self):
        super().__init__()
        self.attn, self.attn_ln = Attention(), nn.LayerNorm(STATE)
        self.cross_attn, self.cross_attn_ln = Attention(), nn.LayerNorm(STATE)
        self.mlp, self.mlp_ln = _mlp(), nn.LayerNorm(STATE)

    def hear(self, audio):
        """What the audio gives every later step to attend to."""
        return _split(self.cross_attn.key(audio)), _split(self.cross_attn.value(audio))

    def forward(self, x, heard, cache, at):
        """x: the tokens from position `at` on. cache: (2, batch, heads, tokens, size), filled up to `at`."""
        h, a, n = self.attn_ln(x), self.attn, x.shape[1]
        cache[0, :, :, at:at + n] = _split(a.key(h))
        cache[1, :, :, at:at + n] = _split(a.value(h))
        k, v = cache[0, :, :, :at + n], cache[1, :, :, :at + n]
        x = x + a.out(_attend(_split(a.query(h)), k, v, causal=n > 1))     # (n > 1 only from the start)
        x = x + self.cross_attn.out(_attend(_split(self.cross_attn.query(self.cross_attn_ln(x))), *heard))
        return x + self.mlp(self.mlp_ln(x))


class Encoder(nn.Module):
    def __init__(self):
        super().__init__()
        self.conv1 = nn.Conv1d(MELS, STATE, 3, padding=1)
        self.conv2 = nn.Conv1d(STATE, STATE, 3, stride=2, padding=1)
        half = STATE // 2
        rates = torch.exp(-math.log(10000) / (half - 1) * torch.arange(half))
        angles = torch.arange(AUDIO_FRAMES)[:, None] * rates[None]
        self.register_buffer("positional_embedding", torch.cat([angles.sin(), angles.cos()], 1))
        self.blocks = nn.ModuleList(EncoderBlock() for _ in range(LAYERS))
        self.ln_post = nn.LayerNorm(STATE)

    def forward(self, mel):
        x = F.gelu(self.conv2(F.gelu(self.conv1(mel)))).transpose(1, 2) + self.positional_embedding
        for block in self.blocks:
            x = block(x)
        return self.ln_post(x)


class Decoder(nn.Module):
    def __init__(self):
        super().__init__()
        self.token_embedding = nn.Embedding(VOCABULARY, STATE)
        self.positional_embedding = nn.Parameter(torch.zeros(MAX_TOKENS, STATE))
        self.blocks = nn.ModuleList(DecoderBlock() for _ in range(LAYERS))
        self.ln = nn.LayerNorm(STATE)
        self.output = nn.Linear(STATE, VOCABULARY, bias=False)

    def start(self, audio):
        """A fresh state for one stretch of audio."""
        shape = (2, audio.shape[0], HEADS, MAX_TOKENS, STATE // HEADS)
        return [(b.hear(audio), torch.zeros(shape, dtype=audio.dtype, device=audio.device)) for b in self.blocks]

    def forward(self, tokens, state, at):
        """The next token's scores, after `tokens` (which start at position `at`)."""
        x = self.token_embedding(tokens) + self.positional_embedding[at:at + tokens.shape[1]]
        for block, (heard, cache) in zip(self.blocks, state):
            x = block(x, heard, cache, at)
        return self.output(self.ln(x[:, -1:]))[:, 0]


class AriaAmt(nn.Module):
    def __init__(self):
        super().__init__()
        self.encoder = Encoder()
        self.decoder = Decoder()
