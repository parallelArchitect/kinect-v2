/* Modified for KinectTrace distribution, 2026: this notice was added. Earlier upstream changes to this file have not been independently established. */
/*
 * This file is part of the OpenKinect Project. http://www.openkinect.org
 *
 * Copyright (c) 2014 individual OpenKinect contributors. See the CONTRIB file
 * for details.
 *
 * This code is licensed to you under the terms of the Apache License, version
 * 2.0, or, at your option, the terms of the GNU General Public License,
 * version 2.0. See the APACHE20 and GPL2 files for the text of the licenses,
 * or the following URLs:
 * http://www.apache.org/licenses/LICENSE-2.0
 * http://www.gnu.org/licenses/gpl-2.0.txt
 *
 * If you redistribute this file in source form, modified or unmodified, you
 * may:
 *   1) Leave this header intact and distribute it under the same terms,
 *      accompanying it with the APACHE20 and GPL20 files, or
 *   2) Delete the Apache 2.0 clause and accompany it with the GPL2 file, or
 *   3) Delete the GPL v2 clause and accompany it with the APACHE20 file
 * In all cases you must keep the copyright notice intact and include a copy
 * of the CONTRIB file.
 *
 * Binary distributions must follow the binary distribution requirements of
 * either License.
 */

/** @file async_packet_processor.h Asynchronous processing of packets. */

#ifndef ASYNC_PACKET_PROCESSOR_H_
#define ASYNC_PACKET_PROCESSOR_H_

#include <libfreenect2/threading.h>
#include <libfreenect2/packet_processor.h>
#include <deque>
#include <stdexcept>

namespace libfreenect2
{

/**
 * Packet processor that runs asynchronously.
 * @tparam PacketT Type of the packet being processed.
 */
template<typename PacketT>
class AsyncPacketProcessor : public PacketProcessor<PacketT>
{
public:
  typedef PacketProcessor<PacketT>* PacketProcessorPtr;

  /**
   * Constructor.
   * @param processor Object performing the processing.
   */
  AsyncPacketProcessor(PacketProcessorPtr processor) :
    processor_(processor),
    shutdown_(false),
    thread_(&AsyncPacketProcessor<PacketT>::static_execute, this)
  {
  }

  virtual ~AsyncPacketProcessor()
  {
    {
      // Hold the mutex so the worker cannot miss the notification between
      // checking shutdown_ and blocking on the condition variable, which
      // would deadlock thread_.join().
      libfreenect2::lock_guard l(packet_mutex_);
      shutdown_ = true;
    }
    packet_condition_.notify_one();

    thread_.join();
  }

  virtual bool ready()
  {
    // The worker decodes outside this mutex. Queue occupancy, not worker
    // execution time, determines whether the parser may hand off a buffer.
    libfreenect2::lock_guard l(packet_mutex_);
    return !shutdown_ && pending_packets_.size() < kQueueCapacity;
  }

  virtual bool good()
  {
    return processor_->good();
  }

  virtual void process(const PacketT &packet)
  {
    {
      libfreenect2::lock_guard l(packet_mutex_);
      // Single USB-parser producer calls ready() before process().
      // A full queue must never be overwritten or silently dropped.
      if (shutdown_ || pending_packets_.size() >= kQueueCapacity)
        throw std::runtime_error("AsyncPacketProcessor queue contract violated");
      pending_packets_.push_back(packet);
    }
    packet_condition_.notify_one();
  }

  virtual void allocateBuffer(PacketT &p, size_t size)
  {
    processor_->allocateBuffer(p, size);
  }

  virtual void releaseBuffer(PacketT &p)
  {
    processor_->releaseBuffer(p);
  }

private:
  PacketProcessorPtr processor_;  ///< The processing routine, executed in the asynchronous thread.
  static const size_t kQueueCapacity = 8;
  std::deque<PacketT> pending_packets_; ///< Ownership transferred per packet.

  bool shutdown_;
  libfreenect2::mutex packet_mutex_; ///< Mutex indicating a new packet can be stored in #current_packet_.
  libfreenect2::condition_variable packet_condition_; ///< Mutex indicating processing is blocked on lack of packets.
  libfreenect2::thread thread_; ///< Asynchronous thread.

  /**
   * Wrapper function to start the thread.
   * @param data The #AsyncPacketProcessor object to use.
   */
  static void static_execute(void *data)
  {
    static_cast<AsyncPacketProcessor<PacketT> *>(data)->execute();
  }

  /** Asynchronously process a provided packet. */
  void execute()
  {
    this_thread::set_name(processor_->name());
    libfreenect2::unique_lock l(packet_mutex_);

    while(!shutdown_)
    {
      // Predicate loop handles a notification arriving before wait().
      while(pending_packets_.empty() && !shutdown_)
        WAIT_CONDITION(packet_condition_, packet_mutex_, l);

      if(shutdown_)
        break;

      // Each queued packet owns a separate buffer. Decoding and returning the
      // buffer must NOT hold the queue mutex (USB handoff stays nonblocking).
      PacketT packet = pending_packets_.front();
      pending_packets_.pop_front();
      l.unlock();
      if(processor_->good())
        processor_->process(packet);
      releaseBuffer(packet);
      l.lock();
    }

    // Shutdown releases queued, unprocessed buffers explicitly.
    while(!pending_packets_.empty())
    {
      PacketT packet = pending_packets_.front();
      pending_packets_.pop_front();
      l.unlock();
      releaseBuffer(packet);
      l.lock();
    }
  }
};

} /* namespace libfreenect2 */
#endif /* ASYNC_PACKET_PROCESSOR_H_ */
