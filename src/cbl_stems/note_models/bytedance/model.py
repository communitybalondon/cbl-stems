"""The note model: a mel spectrogram, four CRNNs (frames, onsets, offsets, velocities), and two
GRUs that combine them. 100 frames a second, 88 keys."""

import torch
import torch.nn.functional as F
from torch import nn

SAMPLE_RATE = 16000
FRAMES_PER_SECOND = 100
N_FFT = 2048
MEL_BINS = 229
KEYS = 88
# The original passes 0.01 as BatchNorm2d's second argument, which is eps, not the momentum it
# was meant to be. The weights were trained that way, so it stays.
EPS_2D = 0.01


class Spectrogram(nn.Module):
    """torchlibrosa's: an STFT as two convolutions, whose filters are in the checkpoint."""

    def __init__(self):
        super().__init__()
        bins = N_FFT // 2 + 1
        self.stft = nn.Module()
        self.stft.conv_real = nn.Conv1d(1, bins, N_FFT, stride=SAMPLE_RATE // FRAMES_PER_SECOND, bias=False)
        self.stft.conv_imag = nn.Conv1d(1, bins, N_FFT, stride=SAMPLE_RATE // FRAMES_PER_SECOND, bias=False)

    def forward(self, x):
        x = F.pad(x[:, None], (N_FFT // 2, N_FFT // 2), mode="reflect")
        power = self.stft.conv_real(x) ** 2 + self.stft.conv_imag(x) ** 2
        return power.transpose(1, 2)[:, None]          # (batch, 1, frames, bins)


class LogMel(nn.Module):
    def __init__(self):
        super().__init__()
        self.melW = nn.Parameter(torch.zeros(N_FFT // 2 + 1, MEL_BINS), requires_grad=False)

    def forward(self, power):
        return 10.0 * torch.log10(torch.clamp(power @ self.melW, min=1e-10))


class ConvBlock(nn.Module):
    def __init__(self, inputs, outputs):
        super().__init__()
        self.conv1 = nn.Conv2d(inputs, outputs, 3, padding=1, bias=False)
        self.conv2 = nn.Conv2d(outputs, outputs, 3, padding=1, bias=False)
        self.bn1 = nn.BatchNorm2d(outputs, EPS_2D)
        self.bn2 = nn.BatchNorm2d(outputs, EPS_2D)

    def forward(self, x):
        x = F.relu(self.bn1(self.conv1(x)))
        x = F.relu(self.bn2(self.conv2(x)))
        return F.avg_pool2d(x, kernel_size=(1, 2))


class CRNN(nn.Module):
    def __init__(self):
        super().__init__()
        self.conv_block1 = ConvBlock(1, 48)
        self.conv_block2 = ConvBlock(48, 64)
        self.conv_block3 = ConvBlock(64, 96)
        self.conv_block4 = ConvBlock(96, 128)
        self.fc5 = nn.Linear(1792, 768, bias=False)
        self.bn5 = nn.BatchNorm1d(768)
        self.gru = nn.GRU(768, 256, num_layers=2, batch_first=True, bidirectional=True)
        self.fc = nn.Linear(512, KEYS)

    def forward(self, x):
        for block in (self.conv_block1, self.conv_block2, self.conv_block3, self.conv_block4):
            x = block(x)
        x = x.transpose(1, 2).flatten(2)
        x = F.relu(self.bn5(self.fc5(x).transpose(1, 2)).transpose(1, 2))
        return torch.sigmoid(self.fc(self.gru(x)[0]))


class NoteModel(nn.Module):
    """(batch, samples at 16 kHz) -> onset, offset, frame, velocity: each (batch, frames, 88), 0..1."""

    def __init__(self):
        super().__init__()
        self.spectrogram_extractor = Spectrogram()
        self.logmel_extractor = LogMel()
        self.bn0 = nn.BatchNorm2d(MEL_BINS, EPS_2D)
        self.frame_model = CRNN()
        self.reg_onset_model = CRNN()
        self.reg_offset_model = CRNN()
        self.velocity_model = CRNN()
        self.reg_onset_gru = nn.GRU(KEYS * 2, 256, batch_first=True, bidirectional=True)
        self.reg_onset_fc = nn.Linear(512, KEYS)
        self.frame_gru = nn.GRU(KEYS * 3, 256, batch_first=True, bidirectional=True)
        self.frame_fc = nn.Linear(512, KEYS)

    def forward(self, audio):
        x = self.logmel_extractor(self.spectrogram_extractor(audio))
        x = self.bn0(x.transpose(1, 3)).transpose(1, 3)
        frame, onset = self.frame_model(x), self.reg_onset_model(x)
        offset, velocity = self.reg_offset_model(x), self.velocity_model(x)
        onset = torch.sigmoid(self.reg_onset_fc(self.reg_onset_gru(torch.cat((onset, onset ** 0.5 * velocity), 2))[0]))
        frame = torch.sigmoid(self.frame_fc(self.frame_gru(torch.cat((frame, onset, offset), 2))[0]))
        return onset, offset, frame, velocity
