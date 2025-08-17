import random


def generate_distribution(n, distribution_func):
    samples = []

    while len(samples) < n:
        x = random.uniform(0, 1)  # candidate sample
        y = random.uniform(0, 1)  # acceptance threshold

        if y < distribution_func(x):
            samples.append(x)

    return samples



def linear_distribution(x):
    return x


import matplotlib.pyplot as plt
import matplotlib
matplotlib.use('TkAgg')  # or 'QtAgg' if you have Qt installed

def plot_histogram(samples, title):
    plt.hist(samples, bins=30, density=True, alpha=0.7)
    plt.title(title)
    plt.xlabel('Value')
    plt.ylabel('Density')
    plt.grid(True)
    plt.show()


if __name__ == "__main__":
    # Generate samples
    samples = generate_distribution(2000, linear_distribution)

    # Plot histogram
    plot_histogram(samples, "Linear Distribution (f(x) = x)")