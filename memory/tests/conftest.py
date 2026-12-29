from pathlib import Path
import sys

plus = Path(__file__).resolve().parents[1] / 'plus'
sys.path[:0] = [str(plus), str(plus / 'core')]
