"""Fill ipsw/cache/ios15-rootless with the pinned rootless/rootful downloads.

Network input preparation only;
every file is checked against its fixed SHA-256. The build itself is offline.
"""
from patches.lib.jailbreak.palera1n_upstream import artifacts


if __name__ == '__main__':
    artifacts.fetch()
    print(f'pinned downloads present in {artifacts.DOWNLOADS}')
